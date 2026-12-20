"""Phase 2 & 3 tests for custom pieces, grooves/notches, caster mobility, and folding wings."""

import csv
import shutil
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workshop import core, cutting, wood
from workshop.review import model, records
from workshop.wood import solids


class SawStandAndWoodUpgrades(TestCase):
    def test_explicit_stock_replaces_frame_and_groups_plates(self):
        project = self.root / "fixture"
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        source = """name = "fixture"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
stock_preset = "us-ply-nominal"
material = "ply"
width_in = 16
depth_in = 12
height_in = 10.75
[[extra_boards]]
id = "post"
material = "spf"
origin_in = [0,0,0]
size_in = ["=preset_frame_w","=preset_frame_t",10]
role = "Uprights"
[[extra_panels]]
id = "cap"
material = "ply"
origin_in = [0,0,10]
size_in = [16,12,"=preset_ply_t"]
role = "Work surface"
"""
        (project / "design.toml").write_text(source, encoding="utf8")
        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        self.assertEqual(report["checks"]["step_solids"], 2)
        self.assertEqual(report["operations"], 0)
        self.assertEqual(report["hardware_count"], 0)
        guide = (dest / "assembly.html").read_text(encoding="utf8")
        for name in ("Uprights", "Work surface"):
            self.assertIn(f"<h2>{name}</h2>", guide)
        data = tomllib.loads(source)
        with self.assertRaisesRegex(ValueError, "extra_hardware"):
            wood.parse(dict(data, casters={}))
        with self.assertRaisesRegex(ValueError, "explicit frame needs"):
            wood.parse(dict(data, extra_boards=[], extra_panels=[]))

    def test_explicit_frame_casters_enable_mobility_and_validate_counts(self):
        project = self.root / "explicit-casters"
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        source = """name = "explicit-casters"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
stock_preset = "us-ply-23-32"
material = "birch-ply"
width_in = 48
depth_in = 24
height_in = 30
[casters]
count = 4
mounted_height_in = 5
plate_in = [3.75, 2.5]
load_rating_kg = 120
payload_kg = 40
payload_cg_z_in = 24
[[extra_boards]]
id = "base-f"
material = "spf"
origin_in = [0, 0, 0]
size_in = [48, 1.5, 3.5]
role = "base"
[[extra_boards]]
id = "base-r"
material = "spf"
origin_in = [0, 22.5, 0]
size_in = [48, 1.5, 3.5]
role = "base"
[[extra_panels]]
id = "top-p"
material = "birch-ply"
origin_in = [0, 0, 29.28125]
size_in = [48, 24, "=preset_ply_t"]
role = "top"
[[extra_hardware]]
id = "c1"
kind = "caster"
piece = "base-f"
at_in = [2, 0.75, 0]
[[extra_hardware]]
id = "c2"
kind = "caster"
piece = "base-f"
at_in = [46, 0.75, 0]
[[extra_hardware]]
id = "c3"
kind = "caster"
piece = "base-r"
at_in = [2, 23.25, 0]
[[extra_hardware]]
id = "c4"
kind = "caster"
piece = "base-r"
at_in = [46, 23.25, 0]
"""
        (project / "design.toml").write_text(source, encoding="utf8")
        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        self.assertIn("mobility", report)
        mob = report["mobility"]
        self.assertEqual(mob["caster_count"], 4)
        self.assertAlmostEqual(mob["finished_elevation_mm"], 35.0 * 25.4, places=2)
        self.assertIn("static_tipping_screening", mob)
        html = (dest / "model.html").read_text(encoding="utf8")
        self.assertIn("c1", html)

        data = tomllib.loads(source)
        data["casters"]["count"] = 6
        with self.assertRaisesRegex(ValueError, "must match"):
            wood.parse(data)

    def test_drawer_stacks_front_and_rear_build_validate_and_cut(self):
        project = self.root / "dual-drawers"
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        source = """name = "dual-drawers"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
stock_preset = "us-ply-23-32"
material = "birch-ply"
width_in = 30
depth_in = 42
height_in = 28
[[extra_panels]]
id = "side-l"
material = "birch-ply"
origin_in = [0, 0.75, 0]
size_in = ["=preset_ply_t", 40.5, 28]
role = "carcass"
[[extra_panels]]
id = "side-r"
material = "birch-ply"
origin_in = ["=30 - preset_ply_t", 0.75, 0]
size_in = ["=preset_ply_t", 40.5, 28]
role = "carcass"
[[extra_panels]]
id = "mid-div"
material = "birch-ply"
origin_in = ["=preset_ply_t", 20.5, 0]
size_in = ["=30 - 2 * preset_ply_t", "=preset_ply_t", 28]
role = "carcass"
[[drawer_stacks]]
id = "front-bank"
origin_in = [0, 0, 0]
size_in = [30, 20.5, 28]
face = "y-"
front_heights_in = [8, 6, 4.5, 4.5, 4.25]
side_inset_in = "=preset_ply_t"
slide_length_in = 18
slide_piece_left = "side-l"
slide_piece_right = "side-r"
[[drawer_stacks]]
id = "rear-bank"
origin_in = [0, 21.21875, 0]
size_in = [30, 20.78125, 28]
face = "y+"
count = 3
drawer_ratios = [2, 1, 1]
side_inset_in = "=preset_ply_t"
slide_length_in = 18
"""
        (project / "design.toml").write_text(source, encoding="utf8")
        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        # 3 carcass panels + 5 front drawers * 6 panels + 3 rear drawers * 6 panels = 51 panels
        self.assertEqual(report["panels"], 51)
        self.assertEqual(report["checks"]["clashes"], 0)
        # 8 drawers * (2 slides + 1 handle) = 24 hardware items
        self.assertEqual(report["hardware_count"], 24)
        hw_csv = (dest / "hardware.csv").read_text(encoding="utf8")
        self.assertIn("front-bank-01-slide-l,slide,side-l", hw_csv)
        self.assertIn("rear-bank-03-handle,handle,rear-bank-03-front", hw_csv)
        cut_dest, cut_rep = cutting.build(project)
        self.assertGreater(cut_rep["sheets"]["stock_count"], 0)
        self.assertEqual(cutting.validate(project), (cut_dest, cut_rep))
        guide = (dest / "assembly.html").read_text(encoding="utf8")
        self.assertIn("<h2>front-bank-01 box</h2>", guide)
        self.assertIn("Identical cuts", guide)

    def test_edge_profiles_pocket_holes_and_specialty_hardware_meshes(self):
        project = self.root / "joinery-routing"
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        source = """name = "joinery-routing"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
material = "birch-ply"
width_in = 36
depth_in = 24
height_in = 10
thickness_in = 0.75
[[extra_boards]]
id = "rail-a"
material = "spf"
origin_in = [0, 0, 0]
size_in = [36, 1.5, 3.5]
role = "frame"
[[extra_panels]]
id = "top-cap"
material = "birch-ply"
origin_in = [0, 0, 3.5]
size_in = [36, 24, 0.75]
role = "top"
[[edge_profiles]]
id = "top-round"
piece = "top-cap"
kind = "roundover"
radius_in = 0.125
face = "z+"
edges = ["front", "left"]
[[edge_profiles]]
id = "top-chamfer"
piece = "top-cap"
kind = "chamfer"
size_in = 0.125
face = "z+"
edges = ["right"]
[[edge_profiles]]
id = "top-rabbet"
piece = "top-cap"
kind = "rabbet"
size_in = 0.375
depth_in = 0.25
face = "z-"
edges = ["back"]
[[pocket_holes]]
id = "ph-rail"
piece = "rail-a"
face = "y+"
edge = "left"
count = 2
[[extra_hardware]]
id = "sl-28"
kind = "slide-28in-locking"
piece = "rail-a"
at_in = [18, 0.75, 1.75]
[[extra_hardware]]
id = "brg-1"
kind = "ucf204-12-flange-bearing"
piece = "rail-a"
at_in = [8, 0.75, 1.75]
[[extra_hardware]]
id = "tt-1"
kind = "t-track-48in"
piece = "top-cap"
at_in = [18, 12, 4.25]
[[extra_hardware]]
id = "rp-1"
kind = "router-insert-plate"
piece = "top-cap"
at_in = [18, 12, 4.25]
"""
        (project / "design.toml").write_text(source, encoding="utf8")
        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        self.assertEqual(report["checks"]["verified_edge_profiles"], 3)
        # 1 rabbet + 2 pocket-hole bores
        self.assertEqual(report["operations"], 3)
        ops_csv = (dest / "operations.csv").read_text(encoding="utf8")
        self.assertIn("pocket-hole", ops_csv)
        self.assertIn("rabbet", ops_csv)
        hw_csv = (dest / "hardware.csv").read_text(encoding="utf8")
        # 1.5" thick rail (38.1 mm) auto-selects pocket-screw-2-1-2
        self.assertIn("pocket-screw-2-1-2", hw_csv)
        guide = (dest / "assembly.html").read_text(encoding="utf8")
        self.assertIn("Pocket holes:", guide)
        self.assertIn("Edge routing:", guide)
        viewer = (dest / "model.html").read_text(encoding="utf8")
        for hid in ("sl-28", "brg-1", "tt-1", "rp-1"):
            self.assertIn(hid, viewer)

    def test_flip_top_sweep_passes_clear_and_rejects_obstacle(self):
        project = self.root / "flip-bench"
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        base = """name = "flip-bench"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
material = "birch-ply"
width_in = 36
depth_in = 24
height_in = 36
thickness_in = 0.75
[[extra_boards]]
id = "post-l"
material = "spf"
origin_in = [0, 0, 0]
size_in = [1.5, 3.5, 36]
role = "frame"
[[extra_boards]]
id = "post-r"
material = "spf"
origin_in = [34.5, 0, 0]
size_in = [1.5, 3.5, 36]
role = "frame"
[[extra_panels]]
id = "flip-deck"
material = "birch-ply"
origin_in = [4, 2, 24]
size_in = [28, 20, 0.75]
role = "flip"
[[keepouts]]
id = "tool-box"
label = "Miter Unit"
origin_in = [6, 4, 24.75]
size_in = [24, 16, 10]
mode = "both"
[[flip_tops]]
id = "miter-flip"
pieces = ["flip-deck"]
keepouts = ["tool-box"]
axis = "x"
pivot_in = [18, 12, 24]
sweep_deg = 180
"""
        (project / "design.toml").write_text(base, encoding="utf8")
        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        self.assertEqual(report["checks"]["flip_tops"], 1)
        self.assertEqual(report["checks"]["flip_top_clashes"], 0)
        viewer = (dest / "model.html").read_text(encoding="utf8")
        self.assertIn("Flipped", viewer)

        blocked = base.replace('name = "flip-bench"', 'name = "flip-blocked"') + """
[[extra_boards]]
id = "blocker"
material = "spf"
origin_in = [10, 10, 14]
size_in = [16, 1.5, 3.5]
role = "frame"
"""
        with self.assertRaisesRegex(ValueError, "Flip-top miter-flip.*interferes with blocker"):
            proj2 = self.root / "flip-blocked"
            proj2.mkdir()
            (proj2 / "out").mkdir()
            (proj2 / "src").mkdir()
            (proj2 / "design.toml").write_text(blocked, encoding="utf8")
            wood.build(proj2)

    def setUp(self):
        tmp = TemporaryDirectory(prefix="saw stand ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.example = core.ROOT / "examples/wood/saw-stand.toml"

    def _copy_saw_stand(self, name="saw-stand", mutate=None):
        project = self.root / name
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        data = tomllib.loads(self.example.read_text(encoding="utf8"))
        data["name"] = name
        if mutate:
            mutate(data)
        lines = []
        scalars = {
            k: v for k, v in data.items() if not isinstance(v, (dict, list))
        }
        for k, v in scalars.items():
            lines.append(f"{k} = {repr(v).replace(chr(39), chr(34))}")
        for table_name in ("frame", "case", "hardware", "prices", "casters"):
            if table_name in data and data[table_name] is not None:
                lines.append(f"\n[{table_name}]")
                for k, v in data[table_name].items():
                    lines.append(f"{k} = {self._toml_val(v)}")
        for array_name in (
            "notches",
            "extra_boards",
            "extra_panels",
            "wings",
            "grooves",
            "extra_hardware",
        ):
            for entry in data.get(array_name, ()):
                lines.append(f"\n[[{array_name}]]")
                for k, v in entry.items():
                    lines.append(f"{k} = {self._toml_val(v)}")
        (project / "design.toml").write_text("\n".join(lines) + "\n", encoding="utf8")
        return project

    @staticmethod
    def _toml_val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, str):
            return f'"{v}"'
        if isinstance(v, list):
            return "[" + ", ".join(SawStandAndWoodUpgrades._toml_val(x) for x in v) + "]"
        return str(v)

    def test_saw_stand_end_to_end_build_validate_review_and_cut(self):
        project = self.root / "saw-stand"
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        shutil.copy2(self.example, project / "design.toml")

        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        checks = report["checks"]
        self.assertEqual(checks["clashes"], 0)
        self.assertEqual(checks["deployed_clashes"], 0)
        self.assertEqual(checks["folded_clashes"], 0)
        self.assertEqual(checks["wings"], 2)
        self.assertEqual(checks["dxf_pockets"], 6)
        self.assertGreater(checks["dxf_pockets"], 0)

        mobility = report["mobility"]
        self.assertEqual(mobility["caster_count"], 4)
        self.assertEqual(mobility["mounted_height_mm"], 127.0)
        self.assertEqual(mobility["finished_elevation_mm"], 660.0)
        self.assertGreater(mobility["static_tipping_screening"]["tipping_horizontal_force_kgf"], 0)
        self.assertIn("wing_edge_vertical_tip_load_kg", mobility["static_tipping_screening"])

        rec = records.read(project)
        desc = records.describe(rec)
        self.assertEqual(desc["metrics"]["finished_elevation_mm"], 660.0)
        self.assertIn("mobility", desc["assumptions"])
        self.assertIn("panel.infeed-wing", desc["features"])
        self.assertIn("panel.outfeed-wing", desc["features"])
        self.assertIn("panel.lower-tray", desc["features"])
        self.assertIn("panel.caster-block-front-01", desc["features"])
        self.assertIn("board.riser-fl", desc["features"])
        self.assertIn("hardware.paddle-switch", desc["features"])
        self.assertIn("op.miter-slot-front", desc["features"])
        self.assertIn("op.notch-fl", desc["features"])

        model_html = (dest / "model.html").read_text(encoding="utf8")
        self.assertIn("Deployed", model_html)
        self.assertIn("Folded", model_html)
        self.assertIn("infeed-wing", model_html)

        items, _ = model.bodies(rec)
        self.assertEqual(len(items), report["pieces"])
        viewer = model.inspection(project, False)
        self.assertTrue(Path(viewer["viewer"]).is_file())

        # Default cutting + partial-panel sheet_sizes_mm cutting.
        cut_full_dir, cut_full = cutting.build(project)
        self.assertEqual(cutting.validate(project), (cut_full_dir, cut_full))

        (project / "src" / "cutting.toml").write_text(
            'sheet_sizes_mm = [[2438.4, 1219.2], [1219.2, 1219.2], [1219.2, 609.6]]\n'
            '[prices]\n"spf 38.1 x 88.9 mm" = 2.10\n"spf 25.4 x 88.9 mm" = 1.60\n'
            '"birch-ply 18 mm" = 84\n"hardboard 6 mm" = 25\n"maple-ply 12 mm" = 70\n',
            encoding="utf8",
        )
        cut_partial_dir, cut_partial = cutting.build(project)
        self.assertEqual(cutting.validate(project), (cut_partial_dir, cut_partial))
        self.assertGreater(
            cut_partial["sheets"]["utilization_percent"],
            cut_full["sheets"]["utilization_percent"],
        )
        self.assertLess(cut_partial["sheets"]["gross"], cut_full["sheets"]["gross"])
        with (cut_partial_dir / "shopping.csv").open(encoding="utf8", newline="") as f:
            shopping = list(csv.DictReader(f))
        groups = {row["group"] for row in shopping}
        self.assertIn("paddle-switch-15a-dual", groups)
        self.assertIn("caster", groups)
        self.assertIn("folding-bracket-16", groups)
        self.assertIn("folding-bracket-20", groups)

    def test_fastener_web_validation_rejects_opposite_face_groove_intrusion(self):
        def add_unsafe_groove(d):
            d["grooves"].append(
                {
                    "id": "unsafe-top-groove",
                    "piece": "top-01",
                    "uv_mm": [100, 30],
                    "size_mm": [50, 30],
                    "depth_mm": 16,
                    "face": "z-",
                    "kind": "groove",
                }
            )

        project = self._copy_saw_stand("web-fail", add_unsafe_groove)
        with self.assertRaisesRegex(ValueError, "unsafe-top-groove"):
            wood.build(project)

    def test_folded_wing_collisions_caught_for_rail_caster_and_drawer(self):
        # 1. Extra board protruding under the wing passes deployed, fails folded.
        def add_blocking_rail(d):
            d["extra_boards"].append(
                {
                    "id": "protruding-tie",
                    "material": "spf",
                    "origin_mm": [762.5, 200, 480],
                    "size_mm": [30, 88.9, 38.1],
                    "role": "tie",
                }
            )

        p_rail = self._copy_saw_stand("fold-rail-clash", add_blocking_rail)
        with self.assertRaisesRegex(ValueError, "Folded wood solids interfere"):
            wood.build(p_rail)

        # 2. Long wing hits the floor/caster envelope when folded.
        def lengthen_wing(d):
            d["wings"][1]["size_mm"] = [920, 610, 18]

        p_floor = self._copy_saw_stand("fold-floor-clash", lengthen_wing)
        with self.assertRaisesRegex(ValueError, "hits the floor"):
            wood.build(p_floor)

        # 3. Front wing folding across the drawer front is flagged as blocking access.
        def add_front_wing(d):
            d["wings"].append(
                {
                    "id": "front-wing",
                    "material": "birch-ply",
                    "size_mm": [500, 240, 18],
                    "hinge_edge": "y+",
                    "hinge_origin_mm": [130, 0, 480],
                    "fold_deg": -90,
                    "bracket_clearance_mm": 0,
                }
            )

        p_drawer = self._copy_saw_stand("fold-drawer-block", add_front_wing)
        with self.assertRaisesRegex(ValueError, "blocks"):
            wood.build(p_drawer)
