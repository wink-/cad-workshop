# Woodworking and cabinetry

Run `./cad example wood` to generate a portable portfolio with 12 projects. On Windows use `.\cad.cmd` in place of `./cad`. Open the printed index locally. Each card links to editable inputs, a 3D model, illustrated assembly instructions, purchase quantities, cut maps and labels. The workbench and four joint examples include full-size paper patterns. Generating the portfolio leaves your projects untouched.

| Start here | What you can change |
| --- | --- |
| [Furniture and storage](furniture.md) | Kitchen, garage and workshop cabinets, shelving, tables, a desk, a bench and the garage workbench. Set measured stock, dimensions, bay contents and fittings. |
| [Joinery](joinery.md) | Adjust the clearances and mating dimensions in a two-piece dado, rabbet, dowel or mortise-and-tenon sample. |
| [Stock and budget](wood-cutting.md) | Enter sheet sizes, available board lengths, prices, trim and kerf. Review quantities, offcuts and costs. |
| [Paper templates](templates.md) | Select a stock piece and face, paper size and tile layout. Check scale and alignment before transfer. |

## Make a 12 ft garage workbench

Choose a new project name. These commands use the [starter](../examples/wood/workbench.toml) with two drawers, open knee space, adjustable shelves, a two-door cabinet and two removable plywood top panels. Edit `projects/garage-bench/design.toml` before building to use your actual measurements. Record the design assumptions in `brief.md`.

```bash
./cad new wood garage-bench --family workbench
./cad build garage-bench
./cad validate garage-bench
./cad review garage-bench
./cad cut garage-bench
./cad cut garage-bench --check
./cad templates garage-bench --piece bay-01-left --paper letter
./cad dashboard garage-bench --portable
```

The last command prints a local index that includes the selected project and its checked exports. Keep it private unless you intend to share that design. After a design edit, repeat from the build step. Use `cad compare garage-bench` to inspect two revisions. The older [cabinet](cabinet.md) workflow remains available for existing projects.

## Read the job

The starter is **3657.6 × 762 × 914.4 mm** in the closed position. All project measurements use millimetres. The origin is the lower front left, with X increasing to the right, Y to the back and Z upward. Keep the same part ID from the stock label through assembly.

1. Open **review.svg** to check the envelope. Rotate **model.html**, select a part, and use the explode and cutaway controls to check the arrangement. Read **assembly.pdf** for the illustrated sequence and keyed parts. Small holes are enlarged for visibility. Use the operation schedule for machining.
2. Check **model.step** against **panels.csv** and **cut-list.csv**. The starter has 33 sheet parts and 27 pieces of lumber. Each STEP solid includes its planned material removals. The build reopens it and checks names, placement, volume, cut centers and solid intersections. **hardware.csv** locates 52 individual fittings and fasteners in assembly coordinates. The parts shown in STEP are wood. Check moving clearances and supplier drilling patterns separately.
3. Cross-check **operations.csv** with **machining.dxf**. The starter has 136 operations across 74 stock views, including plain faces. DXF layers separate stock, bores, pockets, labels and schedules. Coordinates U and V increase from the stock minimum on the two axes remaining after dropping the face normal. For an X face this means Y and Z. Use the center for bores and the low corner for pockets. Depth always goes into the piece.
4. Use **templates.pdf** with the printed side toward you. Paper patterns reverse U on X−, Y+ and Z− faces so they can be placed directly on the designated surface. Check the datum, print a test tile at 100%, measure both 100 mm bars and align the 12 mm overlaps before transferring marks.
5. Start with **cutting.html** and **shopping.csv**. At the example rates, nine 4 × 8 ft sheets cost USD 683.00, seven boards cost USD 55.04 and hardware costs USD 71.68. The USD 809.72 total excludes labor, tax, delivery and unscheduled supplies. Confirm stock, supplier prices and currency before budgeting. The planner searches practical layouts and makes no guarantee of global optimality.
6. Read **checks.json** inside each dated output folder. Validation compares current inputs, output hashes, regenerated schedules and reopened CAD or paper files. Use `cad cut NAME --check` for the separate cut plan. Regenerate the guides for a new revision.

## Before fabrication

Use scrap to check actual material thickness, joinery, pilot holes and hardware fit. The four joint families are adjustable test assemblies. A furniture preset still needs suitable connections for its frame, backs, drawer boxes and supports. Confirm fasteners, anchorage, bracing, load limits, stability, drawer travel and door swing for the installation. The drawings and cut maps have no machine instructions.
