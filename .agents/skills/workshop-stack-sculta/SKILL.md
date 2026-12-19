---
name: workshop-stack-sculta
description: Use Sculta as an optional mesh_compiler companion engine alongside isolated OpenSCAD 2021.01 for fast polyhedral CSG, watertight text3d, STEP/3MF export, and staged strangler rollouts.
---

# Sculta (`mesh_compiler`) companion skill

Sculta is an optional `mesh_compiler` engine alongside isolated `OpenSCAD 2021.01` for fast polyhedral CSG, watertight `text3d`, and non-faceted STEP and 3MF export. Keep `design.toml`, neutral mesh validation (watertightness, bounding box, volume), and the pinned `OpenSCAD 2021.01` runtime intact.

## 1. CLI and MCP usage

Invoke Sculta with explicit pipe dialect, millimeter units, and strict checking:

```sh
sculta eval --dialect pipe --unit mm --strict --out out.stl model.sculta
```

Supported outputs and inspection flags include `.stl`, `.step`, `.3mf`, `--render PNG`, `--draw SVG`, and `--json`. When exposed over MCP, use the bounded tool set (`eval`, `export`, `inspect`, `tx`) and treat returned geometry as candidate output until validated.

## 2. Verified `Sculta-Pipe` syntax and critical gotchas

- **Planar parts: prefer one exact `extrude2d`**: every CAD Workshop part family (spacer, standoff, plate, flange, coupon) is a planar outline with vertical through-holes, so write `name = extrude2d([(x, y), ...], 0, h, holes=[[(x, y), ...], ...])` instead of `box`/`cyl` plus `cut`. It is watertight, needs no booleans, and `workshop.adapters.sculta.layout_to_pipe(layout)` generates it for you.
- **Chord-based circles, not fixed `segs`**: size arc segments from a 0.004 mm sagitta (`2*acos(1 - 0.004/r)` per step). Fixed `segs=64` under-fills large rounds by 0.1-0.16% and can fail CAD Workshop's bore-rim mesh check on big bores; chord-sized loops land within 0.03% of the incumbent mesh.
- **Explicit `z0=` on cylinders**: when you do use `cyl(...)`, always pass `z0=` (for example `cyl(2.25, 7, segs=64, z0=-1, at=(x, y, 0))`). `at=(x, y, z)` centers Z by default.
- **Explicit `z0=0` on base boxes**: always pass `z0=0` on base `box(w, d, h, z0=0)` when matching CAD Workshop's Z=0 datum.
- **Single-clause list comprehensions**: list comprehensions take a **single `for` clause**. Write explicit coordinate lists for 2D hole or boss patterns instead of nested `for ... for ...` comprehensions.
- **Strict millimeter precision**: always pass `--unit mm --strict`.
- **No file-inclusion directives**: never use `import(`, `include(`, or `read(` directives in bounded scripts; `workshop/adapters/sculta.py` rejects them.

## 3. Where the `mesh_compiler` rollout takes effect

- **Enclosure edits** (`Design → Edit enclosure`) honor the stage. Sculta cannot read `.scad`, so each prepared enclosure needs a reviewed `pipe_template` in its private `src/edit-profile.json`: an object mapping selectors to Sculta-Pipe sources that use the same `@name@` numeric placeholders as `template`. The field is excluded from the profile fingerprint, so adding it never invalidates saved versions.
  - `shadow`: OpenSCAD stays authoritative; Sculta parity (bbox ≤ 0.01 mm, volume ≤ 0.05% per part) is recorded as a proof. Selectors without a template are reported as skipped, never as failures.
  - `canary`: Sculta meshes go through the full enclosure inspection (sizes, vents, sampled overlap); any compile or inspection failure falls back to OpenSCAD and records a fallback proof.
  - `promoted`: Sculta only; a missing template or failure stops with `cad stack rollout rollback mesh_compiler`.
- **`cad stack rollout prove mesh_compiler`** compiles a synthetic plate in both engines.
- Measure speed warm: the first OpenSCAD call through WSL includes VM start-up (seconds), warm calls take ~0.4 s, while Sculta takes ~0.15 s. Compare warm runs before claiming a speedup.

## 4. Staged rollout and safety rules

Keep `design.toml`, neutral mesh validation (watertight, bbox, volume), and isolated `OpenSCAD 2021.01` intact. Manage adoption through strangler mode (use `.\cad.cmd` on Windows):

```sh
cad stack rollout status --json
cad stack rollout status --probe --json   # actively verifies OpenSCAD inside WSL
cad stack rollout prove mesh_compiler --backend sculta --json
cad stack rollout set mesh_compiler --backend sculta --stage shadow
cad stack rollout set mesh_compiler --backend sculta --stage canary
cad stack rollout set mesh_compiler --backend sculta --stage promoted
cad stack rollout rollback mesh_compiler
```

- `canary` requires at least 1 passing non-fallback proof; `promoted` requires 3 consecutive passing non-fallback proofs (any failure or fallback resets the streak).
- `rollback` immediately restores `OpenSCAD 2021.01` while preserving history.
- `prove` records into the active workspace. For a disposable trial set `CAD_WORKSPACE` to an absolute path of an empty prepared workspace first.
- On Windows, OpenSCAD runs inside WSL, so the passive adapter list reports it as `available: null` (unverified) until `--probe` runs the real check.
- Never auto-install Sculta, never edit `pyproject.toml`, `uv.lock`, or `setup/apps.toml`, and never judge physical fit from screenshots alone.
- Keep private projects, local paths, and logs out of shared repositories.

See also [workshop-fabrication](../workshop-fabrication/SKILL.md), [workshop-tool-review](../workshop-tool-review/SKILL.md), and [staged slot rollouts](../../../docs/benchmarks.md#staged-slot-rollouts-strangler-mode).
