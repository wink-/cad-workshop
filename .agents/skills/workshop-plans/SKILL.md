---
name: workshop-plans
description: Draft or edit an orthogonal 2D floor plan in CAD Workshop, including wall junctions, doors, windows, room areas and scale-checked DXF and PDF output.
---

# Floor plans

Read AGENTS.md, docs/drafting.md, the brief and survey references locally. Run `./cad` or Windows `.\cad.cmd` from the checkout root. Record the datum, measured faces, units, floor level, paper and scale.

1. Start a new example with `cad new plan studio` or add `--units mm`. Edit projects/studio/design.toml. Keep the measured outside envelope separate from wall centerlines. Check both endpoints at each junction, the host direction for each opening, and hinge and swing independently.
2. Run `cad build studio --json`, `cad validate studio --json` and `cad review studio --strict --json`. Read access.routes and findings. Confirm each occupied room has an intended path from outside. The starter office uses D1 and D3. If D3 is removed, investigate NO_DOOR_ROUTE. Document a deliberate sealed space or partial survey.
3. Verify the overall spans, opening chains, witness points and room labels in the drawing. After reversing a wall or moving a jamb, trace the hinge point and the entire leaf arc against adjacent walls, doors and equipment. Check intermediate angles and the fully open clear width even if the access route still passes. Recheck actual-size PDF printing against the scale bar. Inspect the DXF in model units. Compare revisions through workshop-review.
4. Report measured and assumed dimensions, areas and exclusions, unresolved door clearances and the editable file, PDF, DXF and schedules. A door graph cannot determine accessibility or safe egress. Keep surveys local.
