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

- **Explicit `z0=` on cylinders**: always pass `z0=` on `cyl(...)` (for example `cyl(2.25, 7, segs=64, z0=-1, at=(x, y, 0))`). `at=(x, y, z)` centers Z by default.
- **Explicit `z0=0` on base boxes**: always pass `z0=0` on base `box(w, d, h, z0=0)` when matching CAD Workshop's Z=0 datum.
- **Single-clause list comprehensions**: list comprehensions take a **single `for` clause**. Write explicit coordinate lists for 2D hole or boss patterns instead of nested `for ... for ...` comprehensions.
- **Strict millimeter precision**: always pass `--unit mm --strict` and `segs=64` (or higher for precision bores).
- **No file-inclusion directives**: never use `import(`, `include(`, or `read(` directives in bounded scripts; `workshop/adapters/sculta.py` rejects them.

## 3. Staged rollout and safety rules

Keep `design.toml`, neutral mesh validation (watertight, bbox, volume), and isolated `OpenSCAD 2021.01` intact. Manage adoption through strangler mode (use `.\cad.cmd` on Windows):

```sh
cad stack rollout status --json
cad stack rollout prove mesh_compiler --backend sculta --json
cad stack rollout set mesh_compiler --backend sculta --stage shadow
cad stack rollout set mesh_compiler --backend sculta --stage canary
cad stack rollout set mesh_compiler --backend sculta --stage promoted
cad stack rollout rollback mesh_compiler
```

- `canary` requires at least 1 passing non-fallback proof; `promoted` requires 3 consecutive passing non-fallback proofs (any failure or fallback resets the streak).
- `rollback` immediately restores `OpenSCAD 2021.01` while preserving history.
- Never auto-install Sculta, never edit `pyproject.toml`, `uv.lock`, or `setup/apps.toml`, and never judge physical fit from screenshots alone.
- Keep private projects, local paths, and logs out of shared repositories.

See also [workshop-fabrication](../workshop-fabrication/SKILL.md), [workshop-tool-review](../workshop-tool-review/SKILL.md), and [staged slot rollouts](../../../docs/benchmarks.md#staged-slot-rollouts-strangler-mode).
