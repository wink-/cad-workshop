---
trigger: glob
globs: "projects/**/design.toml,projects/**/src/*.toml,examples/parts/*.toml,examples/custom/*.toml,examples/wood/*.toml,examples/cabinet/*.toml,profiles/**/*.toml,workshop/parts/**,workshop/custom/**,workshop/wood/**,workshop/cabinet/**,workshop/manufacturing/**"
description: Mechanical part, custom enclosure, assembly, woodworking, and manufacturing verification rules for CAD Workshop.
---

# Mechanical, Woodworking & Manufacturing Rules

- Inspect `./cad parts` and `./cad hardware <ID> --json` before modifying fastener hardware interfaces (`part`), `custom` / `profile` solids, or `wood` / `cabinet` designs.
- Keep nominal STEP dimensions (`model.step`) distinct from printer diameter compensation (`print.3mf` / `print.stl`), kerf, bushing offset, and K-factor bend allowances.
- Treat `generic-pla` and sample cost estimates as synthetic defaults. Only calibrate printer compensation from physical coupon measurements (`./cad calibrate`, `./cad measure`); never invent coupon readings.
- Check mating stacks in `src/assembly.toml` with `./cad assembly <name> --json` for solid clashes, driver clearance, blind-hole engagement, and required gaps.
- Verify every edit with `./cad build`, `./cad validate`, and `./cad review`, and confirm manufacturing packages with `./cad manufacture --check --pack`. Leave slicing, machine setup, printing, and purchasing to the user.
