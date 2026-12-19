---
name: workshop-buildings
description: Model or review a shed, architectural design, site, floor levels, IFC exchange, utilities, building drawings and quantities in CAD Workshop.
---

# Shed and building concepts

Read AGENTS.md, docs/buildings.md, the project brief and local design. Run `./cad` or Windows `.\cad.cmd` from the checkout root. Establish floor datum, plan units, measured framing sizes, openings, pitch, overhangs and section cuts.

1. Start a new project with `cad new building shop` or `cad new building shop --from-plan studio`. An imported plan is a separate copy. Keep projects/shop/design.toml authoritative. Preserve wall and opening IDs.
2. Run `cad build shop --json`, `cad validate shop --json` and `cad review shop --json`. Reopen the shell and framing STEP files independently. Match the host wall and jamb offsets to the opening schedule. Equal opening area can hide a shifted window. Inspect model.html in both modes. Use cutaways and framing selection to identify the members above and beside the changed openings. Use the assembled state for dimensions.
3. Compare revisions with workshop-review. Trace each affected host, rough opening, header, sill, cripples, base plates and stud bays through drawings.pdf and cut-list.csv. Changing D1 from 22.25 to 50.25 in on the starter removes one stud. Check net stock and allowance separately.
4. Give paths to the source, model, drawing set, quantity schedules and comparison. Flag unresolved spans, site loads, foundation, connections, permits and stock availability. Never authorize construction or purchasing from a concept model.

## Architecture

Read docs/architecture.md. Use `cad new architecture NAME` for a multi-storey or irregular building, site work, stair, deck, utility layout or IFC project. Add `--from-plan SOURCE` to migrate into a new, separate project. Confirm axes, wall faces, clear heights and slab datums, setback sources and material assumptions. Preserve IDs and reference files.

Build, validate and review each change. Check the DXF layers and PDF plan, section, roof, utility and site sheets. Confirm bar lengths independently. Isolate storeys in the offline viewer. Check net floor area, main and porch roof areas separately, stair openings, terminals, penetrations, quantity allowances, unresolved swings and overhead clearances. Review site warnings before any handoff.

Use `cad import-ifc NAME FILE` for a local IFC. Preserve the authoring model. Only a verified native source can be restored for editing. Use `--reference-only` when reviewing external changes. Keep IFC, GIS, live snapshots and portable exports private. The IFC contains source comments and site coordinates. Do not certify structure, code, egress, utilities or survey boundaries.

## FreeCAD baseline

Use FreeCAD 26.3 and its bundled NativeIFC for desktop handoffs. Follow docs/freecad.md. Verify the selected executable with `cad freecad --path` and `cad doctor --profile bim`. Run `cad bim-check` for both references or `cad bim-check NAME` for a checked project. Report the loaded and reopened counts and any differences. Keep IFC edits in a separate working copy. Never install desktop apps without a request.
