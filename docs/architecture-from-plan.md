# Continue a plan or shed as an architecture project

Use an existing Phase 3 plan or Phase 4 building to start a separate, editable architecture project. The source stays unchanged. Later edits in the original project do not propagate.

```sh
./cad new plan studio
./cad new architecture studio-study --from-plan studio
./cad build studio-study
./cad validate studio-study --json
```

Skip the first line when using an existing project. Use `.\cad.cmd` on Windows. Choose an unused destination name. The same `--from-plan` option accepts a current building project.

## What transfers

The converter reads the original plan using its declared units. Each inch becomes exactly 25.4 mm. It preserves the XY datum, title, revision and sheet scale. The destination uses A3 for Letter, Tabloid, A4 or A3 originals and A2 for A2 or Arch-D. Check that all views fit before plotting.

- The outer wall faces form one counterclockwise ground-level outline. New exterior names start at `ground-w1` on the lowest, leftmost corner. The destination file records the old-to-new host mapping.
- Straight partitions retain their IDs and thicknesses. Their endpoints stop at the faces of supporting walls. The converter checks the total wall footprint, room count and net floor area against the source.
- Door and window offsets are recalculated from the new directed host. A reversed wall reverses both the hinge endpoint and swing side to preserve the door's physical operation. Confirm the jambs, sills, opening heights and swings on the new drawing.
- Room names, label positions and manual drawing dimensions are preserved in comments as reference data in their original units. Architecture generates its own space IDs and dimension chains. Verify important callouts against the original drawing.

## Vertical assumptions

A plan has no vertical construction brief. The new single level starts at Z = 0 with 2438.4 mm clear height and a 150 mm slab. A roof is left open for design. Review the floor datum, foundation and roof before adding storeys.

A building carries over wall height, pitch and overhang. Its joist plus deck depth becomes the ground slab zone. The gable runs east to west. Rafter and roof deck depths are converted from normal thickness to a combined vertical roof thickness. The original framing, cut lists, section locations and waste values remain reference information. The destination represents composite zones and assumes a ground slab. Review materials, structural design, quantities and supports independently.

## Supported layouts

Use an orthogonal outer loop with uniform thickness and one continuous exterior wall per edge. Rectangular and simple stepped outlines can convert. Each interior run needs a simple T joint at each end. Split exterior runs, crossing partitions, unsupported joints or changes in occupied wall area require redesign. The converter checks the new geometry before creation and stops if the conversion cannot preserve it. Keep the original as the reference for any manual reconstruction.
