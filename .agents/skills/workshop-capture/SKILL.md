---
name: workshop-capture
description: Reconstruct local photos, sketches, floor plans, drawings, STL parts and point clouds with calibrated dimensions and explicit evidence.
---

# Capture and check

Read AGENTS.md, docs/capture.md and the input-specific guide. Preserve the original reference and choose an unused project name.

1. Identify the reference plane, datum, measured span or scale, source units, known thickness and the intended use. Record actual measurements in a private TOML file. Mark missing or inferred values. Never assume phone scans use millimeters. For video, record the timestamp and pose for each reference. Calibrate on the same plane as the dimension and cross-check a second known span. Keep pivot positions, hidden offsets and clearances inferred from perspective in a separate assumptions list.
2. Read technical callouts with `cad dimensions INPUT --json` and keep unconfirmed readings as candidates. Check any override or discrepancy with the original.
3. Use the matching `cad capture MODE NAME INPUT` command. For a first attempt use a separate trial name. Review the source overlay, hole indices and wall junctions, original view and inferred dimensions. Record rejected features and assumptions.
4. Run `cad capture-check NAME` for the initial capture and `cad validate NAME --json` for the current geometry. Check independent dimensions. For alterations edit the model source and compare revisions. Preserve the initial reference. Review physical fit and scale with the user before fabrication.
5. Keep scans, photos, floor plans and measurement files local unless explicit sharing was requested.
