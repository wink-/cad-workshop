# Shed exchange test

From the repository root run `./cad example` or `.\cad.cmd example`. The command prints a new directory with two subfolders, `baseline` and `revision`. Each contains the STEP solid, DXF in millimeters, 1:50 geometry-only 3MF, an SVG review sheet and a JSON report. Open `revision/review.svg` first.

The example uses inches in `shed.toml` except for the dimensionless scale. The baseline always uses a 60-inch opening. The supplied revision uses 72 inches. They should measure 1,524 mm and 1,828.8 mm, or 30.48 mm and 36.576 mm in the miniatures. Use a separate copy for experiments so the reference test stays stable.

For an independent check, import each STEP in FreeCAD and measure between jambs. Alternatively, use FreeCAD's Python console to run the following with your actual paths.

```python
import runpy
runpy.run_path(r"/path/to/cad-workshop/examples/shed/check_freecad.py",
               init_globals={"exchange": r"/path/to/cad-workshop/out/shed-RUN"})
```

The script also accepts the output directory as a command-line argument when run by a Python interpreter with FreeCAD and Part available. This is a roofless geometry test. The review drawing is specific to this shape. Inspect slicer bridges before printing. No structural or construction claims are made.
