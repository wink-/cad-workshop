---
name: workshop-parts
description: Create or change a CAD Workshop printable part, specify a hardware interface, check an assembly or prepare a calibration coupon. Use for mounting plates, flanges, spacers, standoffs and gauge strips.
---

# Printable parts and mating components

For a prepared mesh assembly, see [enclosure editing](../../../docs/enclosure-editing.md). Use **Design → Edit enclosure** and start offline. A provider request requires separate user confirmation for its exact text and numeric controls. Keep project files private and use only the registered enclosure workflow with reviewed templates. Compare saved and proposed dimensions and geometry, flag sampled overlap and state the physical checks still needed. Approve only a reviewed proposal with the user's authorization. Retain the original master and history.

Before a batch build use the [machine skill](../workshop-machine/SKILL.md) and `cad machine recommend build`. Supply known peak RAM per job. Keep writes to a single project's files serial.

Work from the workshop root with `./cad` or Windows `.\cad.cmd`. Read AGENTS.md, docs/mechanical.md and the local brief. Preserve uncommitted changes. Confirm which face locates the part, the measured bolt pattern, finished dimensions, printer and material. If real fit is unknown, keep the generic printer assumption visible.

1. Check `cad parts`, `cad hardware M4 --json` or the specified hardware. For a new example run `cad new part fixture --type plate --hardware M4`. Work in projects/fixture/design.toml in mm. Never overwrite an existing project.
2. Resolve the hardware, fit, tolerance and printer compensation independently. Use `cad build fixture --json` and `cad validate fixture --json`. Reopen the nominal STEP and profile-corrected STL and 3MF. `profile` and `custom` designs accept `units = "mm"` or `units = "in"` (`25.4 mm/in` boundary conversion; exports stay in mm), and apply mesh-only `hole_correction_mm` to `holes_mm` / vertical `through` bores while keeping `model.step` nominal. Use `shape = "prism"` in `custom` to fuse `45°` French cleat hooks, gussets, or dovetails directly into one solid. Check minimum wall, both face rims, hole centers and review.svg. A complete circular rim can consist of several joined arcs. Reject gaps, faceted STEP bores and incorrect placement even when the volume matches.
3. Use `cad inspect fixture` for cutaways. If a mating stack is specified use docs/review.md and `cad assembly fixture --json` on the reviewed src/assembly.toml. Check the driver approach, physical stack, bottom clearance and gap requirements. Treat missing evidence as unknown.
4. For edits, invoke workshop-review. Only lock dimensions the brief requires to stay fixed. In the default plate example the X centers are ±30 mm and the finished holes are 4.5 mm.
5. Return the design and revision locations, measurements, outstanding physical checks and the `cad print fixture` handoff. Use real gauge measurements for calibration. Leave printer operation and purchase decisions with the user.

## Optional `brep_kernel` rollout backend

`cad build` automatically honors the active `brep_kernel` rollout stage reported by `cad stack rollout status --json` (`incumbent`, `shadow`, `canary` with automatic fallback to `build123d`, and `promoted`). Record parity proofs against the incumbent with:

```sh
cad stack rollout prove brep_kernel --backend solidcraft --json
```

Run proofs in the intended workspace because they persist. Match the build and validation hashes and `rollout` fields. Check `shadow_parity.passed` in shadow and `backend` plus `fallback_used` in canary. A validated build123d fallback leaves the candidate unverified. Investigate `proof_not_recorded` before relying on the history.

See the [SolidCraft companion skill](../workshop-stack-solidcraft/SKILL.md) for verified JSON command patterns, nominal and compensated exports, checks, and rollback steps. Keep `design.toml`, `out/build-*/`, `checks.json`, and `cad validate` unchanged.
