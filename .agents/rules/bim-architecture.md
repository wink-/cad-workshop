---
trigger: glob
globs: "examples/plans/*.toml,examples/buildings/*.toml,examples/architecture/*.toml,examples/bim/**,workshop/plans/**,workshop/buildings/**,workshop/architecture/**,workshop/bim/**,**/*.ifc,**/*.dxf"
description: 2D floor plan, framed building, multi-storey architecture, and IFC4 BIM rules for CAD Workshop.
---

# BIM, Plans & Architecture Rules

- Preserve unique wall, storey, partition, and opening IDs along with directed centerlines and datums (`+X` east, `+Y` north, `+Z` up); update all connected endpoints when shifting junctions.
- Separate rough openings from clear passage widths, nominal lumber names from measured stock dimensions, and net takeoff quantities from waste allowances.
- Verify floor plans and buildings with `./cad build`, `./cad validate`, and `./cad review --strict` to confirm door routes (`NO_DOOR_ROUTE`), room areas, cut lists, section cuts, and PDF scale bars.
- Check IFC4 round trips against FreeCAD 26.3 NativeIFC via `./cad bim-check` when enabled; remember IFC exports embed `design.toml` including comments and site details.
- Explicitly flag structural loads, spans, foundations, connections, egress, utilities, setbacks, and building code/permits as unverified until reviewed by qualified professionals.
