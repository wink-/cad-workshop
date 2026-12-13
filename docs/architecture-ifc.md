# Exchange an architectural model with IFC

The `architecture` workflow writes IFC4 STEP locally with the workshop's pinned IfcOpenShell. The existing [plan and building exporter](bim.md) has a different scope. Only architectural files with an intact native snapshot can reconstruct an editable architecture project.

## Export the example

Run these commands at the workshop root, using an unused project name. On Windows substitute `.\cad.cmd` for `./cad`.

```sh
./cad new architecture garage-review
./cad build garage-review
./cad validate garage-review
./cad ifc garage-review
```

The last command locates the checked `model.ifc` in the latest build. Geometry is in local millimetres. X points east, Y north and Z up. The storey placement records the finished-floor elevation. Each component uses its own placement relative to the storey. Sloped and oblique sweeps retain their original section and translation.

**Sharing this IFC also shares the design source.** The building carries a compressed copy of `design.toml`, including comments and any site coordinates. Keep private notes and credentials out of that file. The SHA-256 digest checks consistency. It does not establish who authored the file.

## Inspect in Bonsai

[Bonsai](https://bonsaibim.org/) is the current name of BlenderBIM. Use the [installation instructions](https://docs.bonsaibim.org/) for a supported Blender and Bonsai pair. Keep their Python environment separate from the workshop. Preserve a copy of the original revision before exploring edits.

1. Open the IFC project through Bonsai's IFC project controls in a fresh Blender session. In an older BlenderBIM installation use its IFC project open or load command. Select the original `model.ifc`. Allow the application to load IFC coordinates and units.
2. Expand the spatial hierarchy from project to site to building. In the unmodified garage sample, isolate `ground`, then `loft`. Check the 3,048 mm difference between floor datums. The outside wall footprint spans 7,315.2 × 10,972.8 mm. Exclude roof overhangs, footings and the porch from that measurement.
3. Select the overhead door. Look for `D01` in its `CADWorkshop_Element` properties and `ground-w1` as host. Its rough opening is 4,876.8 mm wide by 2,438.4 mm high. Compare a window sill and a stair landing to the issued drawings before relying on the imported view.
4. Isolate the gambrel roof. Compare both slopes to `roofs.csv`. Check the opening through the upper slab and the guard panels. Hide the site surface when checking foundation edges. Compare class, tag, storey, physical material and bounds against `elements.csv` and the IFC checks in `checks.json`.

The envelope consists of actual wall segments around openings. Door and window bodies represent the rough openings, and their properties carry the design IDs and hosts. No second void cuts the segmented wall. Roof facets, floor pieces, treads, posts and railings are individually selectable. Service routes and fixtures are schematic envelopes. Model checks do not approve connections, load capacity, service sizing, clearances, egress or permits.

## Bring an IFC back

```sh
./cad import-ifc garage-copy "path/to/model.ifc" --json
./cad import-ifc survey-view "path/to/reference.ifc" --reference-only --json
```

Use a new name for each import. The command preserves the source locally. For a native IFC, the importer checks the embedded design against actual elements before reconstructing the editable project. A renamed copy receives new project-scoped GlobalIds. Rebuilding the same project preserves IDs for unchanged element keys and classes.

Choose `--reference-only` for a file edited in Bonsai or another authoring system when you want to inspect its actual bodies. A third-party file can contain geometry and relationships beyond the workshop schema. Keep its native source as the editable master. The reference review under `out/import-…/` includes `source.ifc`, `index.html`, `model.html`, `elements.csv`, `report.json` and checksums. Review the warnings and the number of viewable shapes. An object without supported surfaces can appear in the inventory without appearing in the viewer.

The reference reader uses IfcOpenShell to apply placements, openings and declared length units. It reports bounds and renders triangles in local world millimetres. An IFC4 projected coordinate system and map conversion, when present, remain separate from the local viewer coordinates. Check the survey datum, map units and control points in the receiving system before combining sites.

## Check a desktop handoff

The following snippets run inside the receiving application's Python console. Use the absolute path to the trusted checkout and the exact checked revision folder. Keep native dependencies separate from the workshop interpreter. Never run Python supplied by a project file.

```python
import runpy
tools = runpy.run_path("/path/to/cad-workshop/integrations/bim.py")
revision = "/path/to/projects/garage-review/out/architecture-REVISION"
```

In Bonsai with the model open, run `print(tools["audit"](revision))`. This compares the open model with the checked elements.csv using tags, names, roles, materials and containing storeys. Review discrepancies before exchange. Use the full workshop validation for geometry.

In [FreeCAD 26.3](freecad.md), switch to BIM and run `doc = tools["open_freecad"](revision)`. The bridge checks the digest and opens a new NativeIFC project with full Part shapes. It creates a private `bim-…/working.ifc` directory beside the revision. Saving the linked IFC edits that copy. Preserve the original issue and any edits you want to retain. The traditional importer is separate and can fail on obsolete IfcOpenShell settings. Use `./cad bim-check NAME` for an independent read-back of an unchanged handoff.

For a local shape review in FreeCAD or Blender, run `./cad live garage-review` in the workshop and use the [live bridge](review.md) on the printed snapshot. Each storey gets a separate group or collection with its datum in mm. The solids and meshes already have world placements. The bridge retains the role, storey and material on each component. It does not write native edits back to the workshop.
