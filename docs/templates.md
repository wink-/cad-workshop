# Print wood templates at actual size

`cad templates` makes a local PDF from the latest checked wood revision. It sends nothing to a printer. The marks use the same piece IDs, dimensions, faces and cutting depths as the stock and operations schedules.

## Print one piece from Studio

1. Open **Shop Packet → Build Along** and choose a **Piece**. In the 3D workbench you can also click the piece on the mat.
2. Under **Tools**, select **Full-size template** to download a 1:1 PDF of that piece's machined faces. **How to print and transfer** lists the pages, tile grid and zero corner for each face. The page count is the number of sheets at actual size.
3. Print one sheet on the indicated paper at **Actual size (100%)**. Turn off **Fit to page** and mirroring. Measure both 100 mm bars before printing the rest. If either is off, correct the settings and repeat.
4. Group sheets by piece and face. A three-page PDF could be three tiles across one face or patterns for separate faces. For example, **C1/3 R1/1** is the leftmost of three tiles in one row. [Join matching tiles](#check-scale-and-join-tiles) using the crosses and 12 mm overlap.
5. Lay the paper printed side up on the named outside face. Match the zero corner, check the stock edges and verify a known distance. Transfer each mark once. Pocket-hole marks locate the jig. Confirm the setup on scrap.

For a whole project, **Templates** downloads a [combined PDF](#compact-patterns) with its own index and page numbers. Use the full-size patterns for transfer. The index sketches, screen drawings and **Print build guide** pages are for reference.

If a PDF is too large to embed, the piece panel shows a local `cad templates` command. Pieces without machining have no individual download. Use [the command line](#select-the-work) for a blank outline. After a design change, rebuild and match the revision on the new PDF to the current packet.

## Start with a small sample

Choose an unused name. On Windows use `.\cad.cmd` in place of `./cad`.

```sh
./cad new wood pin-fit --family dowel
./cad build pin-fit
./cad validate pin-fit
./cad templates pin-fit --paper letter --json
```

Open the resulting `projects/pin-fit/out/templates-…Z/templates.pdf`. The [dowel sample](joinery.md) has two patterns. Check the center spacing and the opposite viewing directions. Each face should show three 8.1 mm bores at X = 30, 100 and 170 mm.

## Select the work

For an existing workbench named `bench`, use the piece IDs from `panels.csv` or `cut-list.csv` and the face from `operations.csv`.

```sh
./cad templates bench --piece top-01 --face z+ --paper a3
```

- Omit both filters to include every machined face and the principal stock face of each unmachined piece.
- `--piece ID` selects one piece. Adding `--face` selects the requested face, even if it is blank. A blank pattern shows the rectangular stock outline. Check the other faces for machining.
- `--face x+` by itself selects the matching machined faces across pieces. Valid faces are `x+`, `x-`, `y+`, `y-`, `z+` and `z-`.
- Choose `a4` (default), `letter`, `legal`, `a3` or `tabloid`. Each face uses portrait or landscape to minimize the tile count. A single PDF may use both orientations.
- A set above 24 pages requires either a piece selection or `--all`. A single selection is limited to 1,000 pages. For example, the starter workbench's first top panel measures 1828.8 × 762 mm and takes 48 A4 pages. Review the page count before printing.

The neighboring `checks.json` records the source revision and hashes, face order, first pages, dimensions, tile counts and PDF checksum. Export checks the current schedules against that revision and reopens the PDF to check page boxes, scale bars, stock edges, registration marks, pocket edges, bore centers and diameters. Rebuild after editing the design.

## Compact patterns

Run `cad templates NAME --compact --paper letter` to skip outline-only faces, group matching outside views and place multiple small patterns or tiles on a sheet. For a large set, select a part with `--piece ID` or confirm the page count with `--all`. Omit `--compact` for the original single-tile sheets, including blank outlines.

Look up each piece in the visual index. A pattern may apply to several faces, including opposite faces whose projected marks match. Use the zero corner **for your piece** in the index. The caption on the tile describes the first piece in the group. Multiple tiles can share a page. The index lists their pages in grid order, and the column and row tags identify each tile. **Print at 100%** and verify both bars. Pocket-hole marks are jig references. Confirm the jig, stop and stock thickness separately. Reference-only fitting locations do not generate drill marks.

The compact report records pattern IDs, page assignments and each face's orientation. The export reopens the PDF and checks its physical page sizes, scale bars, clipping rectangles, registration marks, stock outlines, bore diameters and machining lines.

## Orient each piece

Look straight at the **outside** of the named face. Keep the printed side toward you. The header identifies the directions and the zero corner of the whole face. Coordinates are local to that piece in millimetres. The DXF and `operations.csv` always use increasing U and V from the piece minimum. The printable view reverses the horizontal direction on three faces so that paper can lie directly on the stock.

| Face | U increases | V increases | Face zero |
| --- | --- | --- | --- |
| X+ | Y right | Z up | lower left |
| X- | Y left | Z up | lower right |
| Y+ | X left | Z up | lower right |
| Y- | X right | Z up | lower left |
| Z+ | X right | Y up | lower left |
| Z- | X left | Y up | lower right |

The solid outline marks the stock edge. Orange crosshairs mark bore centers and shaded rectangles indicate material removed. A rectangular operation's U and V locate its low coordinate corner, which appears on the right when U increases leftward. Depth goes into the piece. Check the depth and operation ID in the schedule before transferring marks. Kerf and tool-radius compensation are separate.

## Check scale and join tiles

1. Choose the matching paper, **Actual size or 100%**, one page per sheet and single-sided printing. Disable fitting, shrinking and mirroring. Print one test page first.
2. Measure the horizontal and vertical bars between the outer ticks. Each must measure **100 mm** to the accuracy your fit requires. If either misses, correct the printer settings and repeat. A PDF scale check cannot measure printer distortion.
3. Use the small locator grid. Column 1 is on the left and row 1 at the bottom. Check the revision ID in each header and keep all titles upright. The dashed edges continue onto a neighboring page. Adjacent tiles share **12 mm** of the pattern.
4. Trim one margin up to its registration crosses. Overlay the corresponding pair on the next sheet with a light behind the paper. Align both marks, confirm grid continuity and tape the sheets. The pale grid is spaced 50 mm apart. Count a repeated hole or pocket in the overlap once.
5. Check the full assembled span and a known center-to-edge distance against the schedule. Mark the stock datums, confirm the face and try a scrap fit before using the intended material.
