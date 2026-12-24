# Wood code mode

Use a wood program when the design depends on where individual boards go. A screen needs correctly spaced slats. A side table may need four legs, a planked top, a drawer that opens, and air below it. For a regular bank of cabinets or a tote rack, use the [furniture templates](furniture.md).

The same layout works in Python, the CLI, Studio and MCP. The wood engine expands each part into the stock used for the 3D preview, STEP solids and cut lists. The program is data. Studio accepts no executable Python or JavaScript in a proposal.

## Choose a check

| Goal | CLI | Agent tool | What to review |
| --- | --- | --- | --- |
| Arrange boards and test a proposed layout | `wood check` | `check_wood_program` | Expanded pieces, contact faces, gaps, joint coverage and individual blank limits. This step reads no existing project. |
| Check a new or existing project | `wood preview NAME` | `preview_wood_program` | Staged STEP, retained requirements, matched bores, actual cutting settings, purchase plan and changes to the master. |
| Apply the reviewed candidate | `wood save NAME --preview HASH` | `save_wood_program` | Send the same input and preview digest. A stale digest requires a new preview. |

A successful check can still include findings about proposed hardware, estimated proportions or missing attachments. Review these before relying on purchase quantities or drill locations.

## Try a dry run

From the repository root, use `./cad` on macOS or Linux and `.\cad.cmd` on Windows.

```sh
./cad wood check --input examples/wood/slatted-panel.json --material ash --json
./cad wood compile screen --input examples/wood/slatted-panel.json --material ash
```

Expect 8 pieces, 12 face contacts and an 800 × 55 × 500 mm envelope. Omit `--input` for UTF-8 JSON on stdin. Check returns a nonzero status for an invalid layout. Compile emits editable native TOML on stdout. Neither command saves a project.

## Preview and save one project without Studio

Use the [display stand](../examples/wood/display_shelves.py) to try the complete workflow. It has three levels, two species, three rounded front edges and 24 proposed dowels. Choose an unused project name. In PowerShell, run this from the repository root. The sample files go into a fresh temporary directory outside the checkout.

```powershell
$demo = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
$inputFile = Join-Path $demo.FullName 'display.wood.json'
$packet = Join-Path $demo.FullName 'display-preview'
.\.cad\venv\Scripts\python.exe -Es -m examples.wood.display_shelves | Set-Content -Encoding utf8 $inputFile
.\cad.cmd wood check --input $inputFile --parts --json
$plan = .\cad.cmd wood preview display --input $inputFile --write $packet --json | ConvertFrom-Json
Join-Path $packet 'index.html'
$plan.checks.requirements
$plan.purchases.items
$plan.purchases.board_plan
$plan.findings
```

The display should measure 400 × 120 × 365 mm. Expect eight STEP solids, two 130 mm clear openings, 24 matched dowel pairs (48 bores) and three 1,000 mm boards. The example marks the joints as proposed. Verify them before building.

Open the printed `index.html` path locally. Inspect `changes`, the effective finishes, material-specific cuts, matched drill pairs, stock lengths and any unresolved findings. The optional `--write` path must be unused and outside the projects directory. Preview stages a real build, reopens STEP, checks saved requirements and `intent.json` and replays the cut plan without creating or modifying the named project. A preview may carry review warnings.

After approving those changes, save the same document with the returned digest.

```powershell
.\cad.cmd wood save display --input $inputFile --preview $plan.preview_sha256 --json
.\cad.cmd validate display --json
.\cad.cmd cut display --check --json
.\cad.cmd review display --json
```

Save verifies the candidate again and publishes an editable `design.toml` plus checked wood and cutting revisions. The digest binds the workspace, project, input, compiled source, previous master, brief, intent, cutting settings and current revision heads. If any change, preview again. Existing masters have a source backup in `out/`. Keep the portable JSON for future program edits. Review the change list before replacing a hand-edited design. The CLI never reads executable code from a proposal.

For the Python equivalent, use another unused project name. The faster `p.check()` and `p.preview()` are useful while arranging pieces.

```python
from pathlib import Path
from tempfile import mkdtemp
from examples.wood.display_shelves import display_shelves

p = display_shelves()
packet = Path(mkdtemp()) / "display-python-preview"
plan = p.preview_project("display-python", write=packet)
print(packet / "index.html")
print(plan["changes"], plan["findings"], plan["purchases"]["board_plan"])
# After reviewing the proposed revision, save it explicitly.
# p.save_project("display-python", plan["preview_sha256"])
```

## Compose with Python

Use the workshop Python. Write your own loops or helper functions locally and pass only the resulting data to the engine. Never run code embedded in an attachment or model reply.

```python
from workshop.wood.program import WoodProgram

p = WoodProgram(units="mm", material="ash", params={"width": 600})
p.stock("square", 40, 40)
p.board("leg", (0, 0, 0), stock="square", axes="zxy", length=300,
        role="leg", count=2, end=("=width-40", 0, 0))
p.board("cap", (0, 0, 300), ("=width", 40, 20), role="top")

report = p.check()
if not report["ok"]:
    raise ValueError(report["issues"])
print(report["size_mm"], report["cuts"])
preview = p.preview()
assert len(preview["meshes"]) == 3
spec = p.spec("Capped frame")
source = p.toml("capped-frame")
```

The small frame illustrates placement and repetition. For a complete furniture example, run the [side table](../examples/wood/side_table.py) with one moving drawer. Its 12 fixed pieces and 6 moving pieces share a 480 × 400 × 600 mm envelope. The slides and pull are separate fittings.

```sh
.cad/venv/bin/python -Es -m examples.wood.side_table | ./cad wood check --material ash
```

```powershell
.\.cad\venv\Scripts\python.exe -Es -m examples.wood.side_table | .\cad.cmd wood check --material ash
```

## Write the data

See the [slatted panel JSON](../examples/wood/slatted-panel.json) for a complete example. The CLI reads this object directly. Python exposes it as `p.data`, MCP calls it `program`, and a Studio wood spec calls it `wood_program`.

| Field | Meaning |
| --- | --- |
| `units` | Required `mm` or `in` for every length. Enter actual stock dimensions. State assumptions for nominal sizes. Reports use mm. |
| `params` | Optional numeric names and [arithmetic formulas](wood.md). Use `"=width-2*leg"` in a numeric field. Use `width`, `depth`, `height` for adjustable outside dimensions when those drive the geometry. |
| `stock` | Named cross sections, for example `{"rail":[35,55]}`. Specify the two actual transverse dimensions in order. |
| `parts` | Fixed members. Each has a unique lowercase `id`, a minimum corner `at` and an XYZ `size`. Optional `role`, `material`, `kind` (`board` or `panel`), and `grain` (`width`, `height`, `none`). Give functional roles such as `slat`, `leg`, `post` or `rail`. |
| `drawers` | Optional clear openings. The native generator adds fronts, boxes, slides and optional pulls. |
| `pockets` | Requested pocket-hole joints. Name both fixed members and the entry face and mating edge. Give a count or offsets. |
| `cuts` | Optional **complete**, independent list of `{"qty":2,"size":[300,40,40],"material":"ash"}` rows. Compares quantities and actual blank dimensions in any order, including moving panels. Material is checked when supplied. |
| `board_lengths` | Allowed lumber purchase lengths in program units. Use `[96]` for eight-foot boards in an inch program. |
| `board_rules` | Optional tighter restrictions by actual section, e.g. `[{"section":[1.5,3.5],"lengths":[96]}]`. |
| `gaps` | Optional stable `id`, an ordered pair of parallel faces and an independent measured size or estimated proportion. |
| `levels` | Required number of distinct horizontal top planes for a named `role`. Give `count` and optional `id`, `per_level` and `min_clearance`. |
| `edge_profiles` | Give `id`, `piece` or repeated group, `kind`, `face`, `edges` and tool dimensions. For example use `{"id":"ease","piece":"front","kind":"roundover","face":"z+","edges":["front"],"radius":3}` in mm. |
| `joints` | Direct face connections. Name the entering piece and receiving mate. Repeated groups expand at their shared faces. |

1. Start at the minimum front-left floor corner. X increases right, Y back and Z up. For `size`, use the spans in that world order. For a named board section, use `stock`, `length` and `axes` together in place of `size`. For example `"zxy"` maps length to Z, first transverse dimension to X and second to Y.
2. Repeat with `count` and either `step` (offset per copy) or `end` (last minimum corner, inclusive). The copies receive stable suffixes such as `-01` and `-02`. A single piece needs neither. Leave gaps and openings empty. Fit short pieces between long pieces. Put crossing pieces on adjacent faces.
3. Keep every fixed part connected through at least one shared face to the rest of the assembly. An edge or a point cannot connect two groups. The check names overlaps and disconnected groups. Keep 1–100 pieces including drawer panels, up to 16 drawer openings, 25–10,000 mm per overall axis and at most 64 KiB of compact program JSON. The CLI input file or stdin stream must fit within 80 KiB including any document header and whitespace.
4. For a front-facing drawer give `id`, `at` and `size` of the clear opening between supports. Use `count` for stacked drawers, `slide_length` for travel and `handles: false` to omit pulls. Optional dimensions include `front_thickness`, `box_thickness`, `reveal`, `side_inset` and `slide_clearance`. Set `front_material` and `box_material` if known. Allow space for the face and rear clearance. The engine checks backing along both slide centerlines and sweeps each moving wood assembly forward with the others closed. Verify actual hardware envelopes, screw engagement and pull-bolt reach through both fronts separately.
5. Recheck until `ok` is true and compare the envelope and parts against the original request. If a board is too long, correct its length or placement. Never adjust a measured cut list to make the check pass.

## Check against a cutting schedule

For explicit board lengths the quick check reports `board_capacity`, `board_trim_mm` and `default_kerf_mm`. The default trim at each end is 5 mm in a metric layout and ¼ inch in an inch layout. Set `--board-trim-mm` for a different allowance. The quick test checks one blank at a time. A single blank occupying all usable length needs no intervening saw cut. The project preview uses the actual `src/cutting.toml` and places kerfs between cuts. Never treat an unpriced fastener as free.

Read `purchases.board_plan` one board at a time. `usable_mm` excludes `total_trim_mm` across both ends. Each cut's `start_mm` is measured from the raw board end. `finished_mm` gives the part length and `span_mm` gives the stock consumed by the blank. When `[rough_lengths_mm]` in `src/cutting.toml` reserves a 215 mm blank for a 200 mm part, the planner needs the full 215 mm. A board with only 210 mm usable fails the preview.

To reconcile a board, add the cut spans, `kerf_loss_mm`, `total_trim_mm` and `offcut_mm`. The result should match `raw_mm` within rounding. Only the offcut remains available. Sheet area stays separate. Check `rate_source` on each shopping row and confirm stock and quotes with the supplier.

For a complete typed schedule, give the unit and one quantity and three actual dimensions per line. For example, the sample screen uses this schedule.

```text
Complete cut list in mm:
6 slats 500 x 80 x 20
2 rails 800 x 55 x 35
```

Designer checks recognized rows in a prompt or a drawing's text against the actual blanks. A fully readable list marked complete also rules out additional pieces. With photos, the vision engine can report the total number of pieces separately from the transcribed cuts. Designer checks that total and explicit component counts against the expanded model. Review the original sheet for missing rows, nominal dimensions and transcription errors. These checks cannot verify the pixels independently.

## Place parts against earlier faces

Use face references to keep a stretcher, shelf or drawer between other parts as you revise the outside dimensions. In the capped frame above, add a rail between the posts.

```python
p.board("rail", (p.face("leg-01.x+"), 0, p.face("cap.z-", -100)),
        (p.between("leg-01.x+", "leg-02.x-"), 20, 60), role="rail")
p.data["params"]["width"] = 720
checked = p.check(include_parts=True)
assert checked["ok"] and checked["parts"][-1]["size_mm"] == [640, 20, 60]
```

The same rail in the program data uses two types of coordinate.

```json
{
  "id": "rail", "role": "rail",
  "at": [{"face": "leg-01.x+"}, 0, {"face": "cap.z-", "offset": -100}],
  "size": [{"between": ["leg-01.x+", "leg-02.x-"]}, 20, 60]
}
```

Use the minimum (`-`) or maximum (`+`) face on the corresponding axis. For a span, list faces from low to high. Add a signed `offset` in program units if needed. Use expanded IDs from earlier fixed parts. A forward reference, wrong axis or reversed span produces a diagnostic. Use `cad wood check --parts --json` to see all min and max coordinates in mm. Keep reference cuts independent of these names and layout parameters.

## Check proportions, purchases and joints together

Consider a painted pine screen. The example below uses five slats and three rails. The first and last slats finish flush with the rail ends. The lower and upper rails each sit four inches from the end of a slat. Assume a drawing explicitly calls for one screw at every crossing.

```python
from workshop.wood.program import WoodProgram

p = WoodProgram(units="in", material="pine")
p.board_lengths(96)
p.board("slat", (0, 0, 0), (1.5, 1.5, 40), role="slat",
        count=5, end=(30.5, 0, 0))
p.board("rail", (0, 1.5, 4), (32, 1.5, 1.5), role="rail",
        count=3, end=(0, 1.5, 34.5))
p.gap("slat-01.z-", "rail-01.z-", 4)
p.gap("rail-03.z+", "slat-01.z+", 4)
p.expect(3, (32, 1.5, 1.5), material="pine")
p.expect(5, (40, 1.5, 1.5), material="pine")
p.joint("crossing", "slat", "rail", kind="screw", length=2.5, expect=15)
report = p.check(include_parts=True)
assert report["ok"] and report["fastener_count"] == 15
draft = p.document("Painted screen")
draft["appearance"] = {"preset": "blue", "finish": "painted-satin"}
```

Keep three kinds of evidence separate.

* **Positions and clearances.** Use `p.along("slat-01.z-", "slat-01.z+", .5, offset=-.75)` for a position tied to the middle of a slat. A measured gap mismatch stops the draft. For an estimated gap from one view, use `p.gap("rail-03.z+", "slat-01.z+", relative_to="slat-01", fraction=.1)`. The reference length is that member's extent on the same axis. A discrepancy over two percentage points prompts review. This visual check never changes a cut.
* **Material and finish.** Set `material` for the whole job and override individual parts for mixed stock. Use `wood` for unspecified lumber. A sampled photo color is a display estimate. It cannot establish a species, grade or coating. Check the [purchase settings](wood-cutting.md) before cutting.
* **Connections.** Use a group ID for repeated contacts or an expanded ID for a single member. Every named member must touch its counterpart. A screw or nail begins on the first member's outside face. A stated length must reach the mate without exiting the back. Use `count` per contact or `points` for exact [u, v] positions in the two remaining XYZ axes, measured from the minimum corner of the shared rectangle. The default is one centered station. `expect` checks the total. For a screw or nail connection with no count in the plan, set `count="unknown"` to record the pair without adding a purchase or a hole. Omit a missing length. Mark inferred connections with `basis="proposed"`.

Supported kinds are `screw`, `wood-screw`, `deck-screw`, `nail`, `dowel` and `glue`. A screw station alone adds no machining. Supply `pilot` (diameter) and `pilot_depth` (total depth from entry) together for a specified pilot. A dowel requires diameter and length and produces two equal-depth mating bores. Glue covers the contact without a hardware item. Hardware markers illustrate placement. Confirm driver access, actual fastener dimensions, edge distances and joint suitability separately.

## Check requested pocket holes

Here the apron rests between two posts. The offsets are illustrative. Use the specified joinery and actual jig settings for your project.

```python
from workshop.wood.program import WoodProgram

p = WoodProgram(units="mm", material="ash", params={"width": 650})
p.board("post", (0, 0, 0), (40, 40, 350), role="leg", count=2, end=("=width-40", 0, 0))
p.board("apron", (p.face("post-01.x+"), 10, 260),
        (p.between("post-01.x+", "post-02.x-"), 20, 90), role="rail")
for index, side in enumerate(("-", "+"), 1):
    p.pocket(f"end-{index}", "apron", f"post-{index:02d}",
             face="y+", edge="x" + side, offsets=[22, 68])
assert p.check()["pocket_count"] == 4
```

A program row can use `{"id":"end-1","piece":"apron","mate":"post-01","face":"y+","edge":"x-","offsets":[22,68]}`. The hole enters through `face`. The perpendicular `edge` must meet the named `mate`. Offsets start at the minimum on the remaining axis. Supply a `count` instead for even placement. Optional `setback` controls the distance from the mating edge.

The native engine checks the nominal mid-thickness exit against the receiving piece at each station. It emits a pocket entry and a scheduled screw per position. The STEP and DXF checks verify the modeled bores. Jig angle, screw path, material strength and actual engagement still need review. Do not assume two touching boards are fastened.

## Keep the original brief on revision

Use stable part IDs. For example `p.gap("bottom.z+", "middle.z-", 180, id="lower")` preserves an exact opening, while `p.levels("slat", 3, per_level=4, min_clearance=180)` requires three sets of four horizontal slats and a minimum opening between each set. The engine recognizes repeated horizontal shelves and equal groups of horizontal slats, but cannot infer the owner's target clearance. State it independently. A gap measures two named faces. Verify separately that other pieces leave the entire usable space clear.

Compilation writes independent `[[requirements.gaps]]`, `[[requirements.cuts]]`, `[[requirements.levels]]`, `[[requirements.materials]]`, `[[requirements.joints]]` and `[[requirements.pockets]]` rows as applicable. Each named part with a known material keeps its species even if two identical blanks could trade places on the cut list. Blank sizes refer to pre-machining stock. A visual ratio remains an estimate.

The checks run on resolved components and again against the reopened STEP extents and schedules. A project preview keeps omitted targets and refuses a conflicting candidate. The native rebuild detects missing named requirements from the previous revision. Use a new project for a different brief. Leave any independent `intent.json` unchanged.

When revising an explicit frame, the compiler carries forward native `screw_joints`, `extra_hardware`, `pull_mounts` and `pending_slides` for rechecking against the new parts. Confirm the stations and fit when a piece changes. An edit that omits `wood_program.edge_profiles` keeps the saved profiles. Supply a complete replacement list to change them, or an empty list to remove them. Omitted appearance maps also carry forward. To replace the finish assignments for a group, supply its complete `appearance.materials` or `appearance.parts` map. Check `changes` and the new preview before saving.

Inspect `missing_ends` for unconnected bearing ends, even on a concept with no specified hardware. A direct joint schedule with an attachment at just one end of a spanning member fails. Proposed hardware remains flagged for confirmation. For each checked dowel, `dowel_pairs` identifies the matching `-a` and `-b` operations and the point on the common face in assembly coordinates. Drill coordinates in `operations.csv` are local to each part.

Use `p.material_finish("ash", color="#282c2f", finish="stained", sheen="matte")` and `p.part_finish("front-01", sheen="satin")` to change the appearance without changing the purchased wood. These become `appearance.materials` and `appearance.parts` in the portable document. The most specific value for each attribute wins. Confirm actual surface samples separately.

## Move between Studio and code

Use **Parts → Save layout** in Designer to save a `.wood.json` file. It contains editable data and appearance, with no reference images or project credentials. Drop one saved layout or one standalone program into **Design** to get a checked local preview. This does not call a model or save a project. Keep the original brief and measurement evidence separately. Confirm any estimates before promoting the design.

To write the same file from Python, run the following with the checked `p` above. Choose a fresh local destination. The CLI reads either format.

```python
import json
from pathlib import Path
from tempfile import mkdtemp

destination = Path(mkdtemp()) / "apron.wood.json"
with destination.open("x", encoding="utf-8") as stream:
    json.dump(p.document("Apron frame"), stream, indent=2)
print(destination)
```

## Use the agent tools

Read the fabrication guide with `get_skill` and `{"name":"fabrication"}`. All three wood tools return successful results as both `structuredContent` and JSON text. Check `isError` for a failed tool call and `ok` for the layout verdict. On a named connection with `--allow-skills --allow-preview`, use `check_wood_program` with `program`, optional `material`, `appearance`, `board_trim_mm` and `include_parts` for actual face coordinates. For a checked project preview, call `preview_wood_program` with `document` equal to the full portable object or bare program. Set `include_mesh` to true for staged bodies when preview access is enabled. A large assembly may return simplified geometry or a warning. Use the measured checks for dimensions.

Only `cad mcp NAME --allow-wood-write` adds `save_wood_program`. Supply `document` and the corresponding `preview_sha256`. This flag cannot be combined with `--studio`. It grants no provider or machine access. The regular build and validate flag does not grant wood saves.

When [Designer draft tools](zen-motion.md) are enabled, use `designer_create` with a new name, `kind: "wood"` and a `spec` containing `kind`, `material`, `title` and `wood_program`. Keep the latest digest for edits. Use `designer_preview` to inspect the result. Use `designer_revise` for a complete replacement spec or a supported dimension edit. `designer_promote` stages a checked candidate. Only the operator can accept it in Studio.

## Verify the build

Keep the editable program with its private draft. Compilation expands repeats and resolves formulas to explicit board coordinates. After manual edits, treat the edited `design.toml` as the master. The preview and save workflow above already builds both wood and cutting revisions. Use the following commands to rebuild after manual changes.

Run `cad build NAME --json`, `cad validate NAME --json`, `cad cut NAME --json`, `cad cut NAME --check --json` and `cad review NAME --json`. Compare piece IDs, sizes and hardware against the drawings and reopened STEP file. Check stock availability, kerf and trim in the [cut plan](wood-cutting.md). Label unresolved joinery, stability, anchorage, fasteners, movement and loads. A connected layout is a geometric check only.
