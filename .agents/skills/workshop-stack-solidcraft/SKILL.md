---
name: workshop-stack-solidcraft
description: Use SolidCraft CLI for the CAD Workshop brep_kernel. Verify strict JSON commands, nominal STEP, printer-corrected STL and 3MF, shadow parity, canary fallback and rollback.
---

# SolidCraft (`brep_kernel`) companion skill

SolidCraft is an optional `brep_kernel` engine alongside incumbent `build123d`. Integrate it strictly through neutral STEP, STL, and 3MF exchange so `design.toml`, `out/build-*/`, `checks.json`, and `cad validate` remain authoritative. DXF output stays on `ezdxf` in `drafting_2d`.

## 1. CLI and built-in reference lookup

Use the local `solidcraft-cli` binary directly only for authorized checks or adapter runs. Look up exact schemas before writing script JSON:

```sh
solidcraft-cli skill solidcraft-modeling reference.md
solidcraft-cli commands --id solid.fillet
solidcraft-cli run script.json --param-check strict --validation each_step --quiet
solidcraft-cli run script.json --param-check strict --out model.step
solidcraft-cli run script.json --param-check strict --out model.step --out print.stl --chord 0.004 --flat-faces compact --curved-faces chord
```

SolidCraft CLI 0.67.1 accepts `--param-check strict` on `run`. The `eval` subcommand rejects this flag. Use the registered adapter and a fresh output directory. For a headless MCP dry run compare body count, volume, feature errors and actual hole centers before discarding the trial.

## 2. Verified JSON command patterns for CAD Workshop part families

Keep geometry in millimeters on the Z=0 base datum:

- **`spacer` / `flange`**: create the main cylinder with `solid.cylinder` (`operation: "new"`, `body_name: "Part"`), then subtract bores with through-hole cuts (`solid.cylinder`, `operation: "cut"`, `targets: ["Part"]`, `base: [x, y, -1]`, `height: h + 2`).
- **`plate`**: create the blank with `solid.box` (`corner: [-w/2, -d/2, 0]`), apply `solid.fillet` on the 4 vertical corner midpoints (`[±w/2, ±d/2, h/2]`), then apply through-hole cuts (`targets: ["Part"]`, `base: [x, y, -1]`, `height: h + 2`).
- **`standoff` (6-vertex hex) & `coupon` (5-vertex clipped strip)**: author the closed 2D outline with `sketch.create {"plane": "XY", "name": "Profile"}` and `sketch.line {"points": [...], "closed": true}`, extrude with `solid.extrude {"distance": h, "operation": "new", "body_name": "Part"}`, then apply through-hole cuts.

## 3. Meshing: neutral by default, native on request

Use `workshop.adapters.solidcraft.export_part(folder, nominal, printable)`. The default `mesh="neutral"` tessellates SolidCraft STEP with the shared OCCT mesher. `mesh="native"` uses SolidCraft STL at a 0.004 mm chord with compact flat faces. Recheck bore rims before changing that chord.

The STEP master always uses the nominal layout. When compensation changes the printable bore, a second invocation generates the print geometry. Test both zero and nonzero correction and verify that the nominal dimensions remain unchanged. The adapter stages and inspects all three files before publication. If Windows denies replacement, close the file holding the lock and recheck the earlier set before retrying.

## 4. Verified gotchas

- **Plain-number edge picks**: edge selection coordinates (for example `solid.fillet`) must be exact plain-number midpoints, not expressions.
- **Fillet before shell**: fillet exterior edges before shelling so internal wall offsets propagate cleanly.
- **No CLI DXF export**: `solidcraft-cli` does not export `dxf`; keep 2D plans, machining outlines, and templates on `ezdxf`.
- **Multi-body interference**: run `inspect.interference` on multi-body assemblies to catch overlaps.
- **Digital vs. physical verification**: never judge fit from screenshots alone; validate STEP/3MF dimensions numerically and confirm physical fit with gauge measurements.
- **Timing** — report CLI execution and whole-build time separately. Include Python startup, STEP readback and mesh inspection in the latter.

## 5. Staged rollout and safety rules

Run `cad workspace show` first. Set `CAD_WORKSPACE` to a prepared disposable workspace for trials. In **Advanced Studio → Benchmarks → Adoption & Skills → Engine checks**, **Test SolidCraft CLI** runs the same synthetic proof as the command below. Use `.\cad.cmd` on Windows.

```sh
cad stack rollout status --json
cad stack rollout status --probe --json
cad stack rollout prove brep_kernel --backend solidcraft --json
```

Read the CLI exit code and top-level `passed`, `comparison_basis` and `error`. Discovery and a version probe alone cannot prove geometry. To start an authorized shadow trial use `cad stack rollout set brep_kernel --backend solidcraft --stage shadow`. Verify a real `cad build NAME --json` with `cad validate NAME --json`. Match file hashes and the `rollout` fields. Shadow retains build123d and records `shadow_parity.passed`. In canary and promoted modes check `backend`, `fallback_used` and any `proof_not_recorded` warning.

- `canary` requires at least 1 passing non-fallback proof; `promoted` requires 3 consecutive passing non-fallback proofs (any failure or fallback resets the streak).
- Use `cad stack rollout rollback brep_kernel` to restore `build123d` while preserving history. A promoted failure stops the build. Stage changes require authorization.
- In a disposable canary trial, set `CAD_WORKSHOP_SOLIDCRAFT_CLI` to a missing path for one child process. Confirm build123d produced a valid revision, the fallback is visible and the streak reset. Restore the environment and recheck the real CLI.
- Never auto-install SolidCraft, never run candidate installs without explicit authorization, and never edit `pyproject.toml`, `uv.lock`, or `setup/apps.toml` from an agent task.
- Keep private projects, local paths, and logs out of shared repositories.

See also [workshop-parts](../workshop-parts/SKILL.md), [workshop-tool-review](../workshop-tool-review/SKILL.md), and [staged slot rollouts](../../../docs/benchmarks.md#staged-slot-rollouts-strangler-mode).
