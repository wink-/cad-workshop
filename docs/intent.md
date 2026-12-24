# Checking design requirements

A valid model can still have the wrong dimensions. Record an acceptance brief separately from the model, then check the actual candidate. A project without `intent.json` keeps its existing workflow. Requirements are local project data. On Windows use `.\cad.cmd` for `./cad`.

## Try a change without touching a personal design

Start `./cad app --demo --open` and open **Mounting plate**. Select **Record requirements**, choose **step.x_mm**, enter **92** and record the brief. Enter **90** for the width. The preview lists the discrepancy and disables saving. Choose **Reset**, then **Find correction**. Select **dimensions.width_mm** and calculate the preview. Inspect the proposed 92 mm width and hole pattern. Only **Save revision** changes the master. Demo projects disappear when the server stops.

The UI creates exact numeric requirements. Retain the current value to lock a field. To change a reviewed brief or add derived measurements, edit the project's intent.json deliberately and refresh. Changing the brief invalidates an open edit. Keep human approval of the brief separate from the agent proposing corrections.

## Command line

Run these commands with a new project name. The first check at 90 mm is expected to exit 1. The solver and temporary checks leave the master and saved revisions untouched.

```sh
./cad new part intent-demo --type plate --hardware M4
./cad build intent-demo
./cad intent list intent-demo
./cad intent init intent-demo --target step.x_mm=92 --lock source.dimensions.pitch_x_mm
./cad intent check intent-demo --set dimensions.width_mm=90 --json
./cad intent suggest intent-demo --vary dimensions.width_mm
./cad intent check intent-demo --set dimensions.width_mm=92 --json
```

`init` writes once. Targets and locks become independent numeric requirements. Repeat the target, lock, set or vary option for multiple fields. A proposed change uses an editable name without the source prefix. Use the Design page to preview and explicitly save. After a save run `./cad validate intent-demo` and `./cad intent check intent-demo`. A bare build can produce an intermediate revision that still misses the brief. The app checks requirements again on save and restore. App validation, `cad validate`, `cad print` and `cad release` enforce them too. Direct edits, raw exports, manufacturing and other commands do not substitute for a passing intent check. Verify the same revision before any fabrication.

## Evidence and units

| Field family | Evidence |
|---|---|
| step.x_mm, step.y_mm, step.z_mm, step.solids | Axis-aligned bounds and solid count from reopened, hash-checked STEP on workflows with model.step |
| source.* | Editable input fields in original units, including named openings |
| metric.* | Review metrics, including design quantities, areas, pitch, computed clearances and dimensions |
| feature.* | Review features, such as feature.opening.D1.width_mm or a bore schedule. Numeric lists use zero-based indices |
| review.findings, review.unreachable | Review issue count and number of unreachable rooms where supported |

Run `cad intent list` to discover supported numeric fields for the actual revision. Verify feature IDs and units after topology changes. The project units describe the source. STEP and fields ending in _mm use millimeters. For example, a 40 inch opening corresponds to 1016 mm. A roof pitch of 5 means 5 in 12. The checker never guesses units.

For [named wood programs](wood-program.md), native `requirements` retain the supplied gap targets, tier counts, cut schedule and attachment patterns. These survive compilation independently of `intent.json`. Examples of recorded measurements include `feature.gap.lower.actual_mm`, `feature.levels.slat.count` and `feature.levels.slat.clearances_mm.0`. Use IDs from the current revision. A project preview checks both kinds of evidence before offering a save.

## Example clearance rule

For a centered 90 mm board with two equal housing walls, free space on one side equals half the case width minus the wall thickness and 45 mm. This example expects a custom design called enclosure with a parameter named wall. Use the actual project name and kind.

```json
{
  "schema": 1,
  "project": "enclosure",
  "kind": "custom",
  "units": "mm",
  "rules": {
    "side clearance mm": {
      "terms": {"step.x_mm": 0.5, "source.parameters.wall": -1},
      "offset": -45,
      "target": 2.6,
      "tolerance": 0.001
    },
    "source.parameters.wall": 2.4,
    "step.solids": 1,
    "review.findings": {"max": 0}
  }
}
```

Each rule accepts a number, a target with optional nonnegative absolute tolerance, or inclusive min and/or max bounds. Derived rules sum up to 16 weighted measurements plus an optional offset. Coefficients and unit conversions are explicit. Use a precision appropriate for the exported data. Numerical tolerance is separate from a physical fit allowance.

The solver perturbs only one to eight selected editable parameters and estimates local sensitivities from rebuilt evidence. It makes at most two least-squares updates. It reopens the result and withholds the proposed changes if any recorded requirement remains unmet. This approach suits continuous dimensions. Do not rely on it for discrete quantities, topology changes or global optimization. Inspect all other dimensions, print clearances, material behavior and structural requirements separately.

The project backup includes intent.json. Use `--include intent.json` when first adding it to an authorized private project sync. The design release manifest includes a digest of the reviewed brief. Archive verification alone cannot reconstruct the private brief or attest to who approved it.
