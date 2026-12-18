---
name: workshop-stack-solidcraft
description: Use SolidCraft as an optional brep_kernel companion engine alongside build123d in CAD Workshop via neutral STEP, STL, and 3MF exchange and staged strangler rollouts.
---

# SolidCraft (`brep_kernel`) companion skill

SolidCraft is an optional `brep_kernel` engine alongside incumbent `build123d`. Integrate it strictly through neutral STEP, STL, and 3MF exchange so `design.toml`, `out/build-*/`, `checks.json`, and `cad validate` remain authoritative. DXF output stays on `ezdxf` in `drafting_2d`.

## 1. CLI and built-in reference lookup

Use the local `solidcraft-cli` binary directly only for authorized checks or adapter runs. Look up exact schemas before writing script JSON:

```sh
solidcraft-cli skill solidcraft-modeling reference.md
solidcraft-cli commands --id solid.fillet
solidcraft-cli eval --param-check strict script.json
solidcraft-cli run script.json --out model.step --out print.stl --chord 0.004
```

Use `--param-check strict` whenever validating parameter bindings or generated command payloads.

## 2. Verified JSON command patterns for CAD Workshop part families

Keep geometry in millimeters on the Z=0 base datum:

- **`spacer` / `flange`**: create the main cylinder with `solid.cylinder` (`operation: "new"`, `body_name: "Part"`), then subtract bores with through-hole cuts (`solid.cylinder`, `operation: "cut"`, `targets: ["Part"]`, `base: [x, y, -1]`, `height: h + 2`).
- **`plate`**: create the blank with `solid.box` (`corner: [-w/2, -d/2, 0]`), apply `solid.fillet` on the 4 vertical corner midpoints (`[±w/2, ±d/2, h/2]`), then apply through-hole cuts (`targets: ["Part"]`, `base: [x, y, -1]`, `height: h + 2`).
- **`standoff` (6-vertex hex) & `coupon` (5-vertex clipped strip)**: author the closed 2D outline with `sketch.create {"plane": "XY", "name": "Profile"}` and `sketch.line {"points": [...], "closed": true}`, extrude with `solid.extrude {"distance": h, "operation": "new", "body_name": "Part"}`, then apply through-hole cuts.

## 3. Single-invocation export and 3MF normalization

When `nominal == printable` (no per-printer bore offset difference), pass both outputs in one `solidcraft-cli run` invocation to avoid building the B-Rep twice:

```sh
solidcraft-cli run script.json --out model.step --out print.stl --chord 0.004
```

Normalize exported STL triangles into a clean, untransformed, millimeter-unit, non-ZIP64 3MF container before handing the mesh to `cad validate`.

## 4. Verified gotchas

- **Plain-number edge picks**: edge selection coordinates (for example `solid.fillet`) must be exact plain-number midpoints, not expressions.
- **Fillet before shell**: fillet exterior edges before shelling so internal wall offsets propagate cleanly.
- **No CLI DXF export**: `solidcraft-cli` does not export `dxf`; keep 2D plans, machining outlines, and templates on `ezdxf`.
- **Multi-body interference**: run `inspect.interference` on multi-body assemblies to catch overlaps.
- **Digital vs. physical verification**: never judge fit from screenshots alone; validate STEP/3MF dimensions numerically and confirm physical fit with gauge measurements.

## 5. Staged rollout and safety rules

Keep `design.toml`, `out/build-*/`, `checks.json`, and `cad validate` unchanged. Manage adoption through strangler mode (use `.\cad.cmd` on Windows):

```sh
cad stack rollout status --json
cad stack rollout prove brep_kernel --backend solidcraft --json
cad stack rollout set brep_kernel --backend solidcraft --stage shadow
cad stack rollout set brep_kernel --backend solidcraft --stage canary
cad stack rollout set brep_kernel --backend solidcraft --stage promoted
cad stack rollout rollback brep_kernel
```

- `canary` requires at least 1 passing non-fallback proof; `promoted` requires 3 consecutive passing non-fallback proofs (any failure or fallback resets the streak).
- `rollback` immediately restores `build123d` while preserving history.
- Never auto-install SolidCraft, never run candidate installs without explicit authorization, and never edit `pyproject.toml`, `uv.lock`, or `setup/apps.toml` from an agent task.
- Keep private projects, local paths, and logs out of shared repositories.

See also [workshop-parts](../workshop-parts/SKILL.md), [workshop-tool-review](../workshop-tool-review/SKILL.md), and [staged slot rollouts](../../../docs/benchmarks.md#staged-slot-rollouts-strangler-mode).
