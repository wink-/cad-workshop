"""Tests for woodshop DFM warnings in cad review and cad cut."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workshop import cutting, packet, wood
from workshop.review import records


def _make_project(root, name, design_toml, cutting_toml=None):
    folder = root / name
    (folder / "out").mkdir(parents=True)
    (folder / "src").mkdir(parents=True)
    (folder / "design.toml").write_text(design_toml, encoding="utf8")
    if cutting_toml is not None:
        (folder / "src" / "cutting.toml").write_text(cutting_toml, encoding="utf8")
    return folder


class WoodDfmWarningsTests(TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory(prefix="cad-dfm-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_narrow_pocket_hole_pair_and_unfastened_part_detected_and_cleared(self):
        bad_toml = """name = "dfm-bad"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
width_in = 19.5
depth_in = 14.5
height_in = 24.0
material = "pine"
thickness_in = 0.75

[[extra_boards]]
id = "leg-l"
material = "pine"
origin_in = [0.0, 0.0, 0.0]
size_in = [1.5, 1.5, 23.25]
role = "leg"

[[extra_boards]]
id = "leg-r"
material = "pine"
origin_in = [18.0, 0.0, 0.0]
size_in = [1.5, 1.5, 23.25]
role = "leg"

[[extra_boards]]
id = "rail-front"
material = "pine"
origin_in = [1.5, 0.0, 21.75]
size_in = [16.5, 0.75, 1.5]
role = "rail"

[[extra_boards]]
id = "top-a"
material = "pine"
origin_in = [0.0, 0.0, 23.25]
size_in = [19.5, 7.25, 0.75]
role = "top"

[[extra_boards]]
id = "top-b"
material = "pine"
origin_in = [0.0, 7.25, 23.25]
size_in = [19.5, 7.25, 0.75]
role = "top"

[[extra_boards]]
id = "floating-back"
material = "pine"
origin_in = [1.5, 13.75, 16.0]
size_in = [16.5, 0.75, 7.25]
role = "case-back"

[[pocket_holes]]
id = "ph-rail-l"
piece = "rail-front"
face = "y+"
edge = "x-"
setback_in = 1.0
offsets_in = [0.4, 1.1]

[[pocket_holes]]
id = "ph-rail-r"
piece = "rail-front"
face = "y+"
edge = "x+"
setback_in = 1.0
offsets_in = [0.4, 1.1]
"""
        proj = _make_project(self.root, "dfm-bad", bad_toml)
        wood.build(proj)
        desc = records.describe(records.read(proj))
        by_code = {f["code"]: f for f in desc["findings"]}
        self.assertIn("NARROW_POCKET_HOLE_PAIR", by_code)
        self.assertIn("rail-front", by_code["NARROW_POCKET_HOLE_PAIR"]["action"])
        self.assertIn("UNFASTENED_WOOD_PART", by_code)
        unfastened = set(by_code["UNFASTENED_WOOD_PART"]["evidence"]["pieces"])
        self.assertIn("floating-back", unfastened)
        self.assertIn("top-a", unfastened)
        self.assertIn("top-b", unfastened)
        # Legs receive pocket screws from rail-front so they are fastened.
        self.assertNotIn("leg-l", unfastened)
        self.assertNotIn("leg-r", unfastened)

        parts = packet._build_guide(packet.collect(proj), paper=True)["parts"]
        by_id = {part["id"]: part.get("advisories", []) for part in parts}
        self.assertIn("Crowded pocket holes", by_id["rail-front"][0])
        self.assertIn("No modeled connection", by_id["floating-back"][0])
        self.assertEqual(by_id["leg-l"], [])

        # Now fix all DFM issues: single centered pocket hole on 1x2 rail,
        # pocket holes on floating-back, and figure-8 clips on top-a (top-b is edge-glued).
        fixed_toml = bad_toml.replace("offsets_in = [0.4, 1.1]", "offsets_in = [0.75]") + """
[[pocket_holes]]
id = "ph-back-l"
piece = "floating-back"
face = "y+"
edge = "x-"
setback_in = 1.0
offsets_in = [1.5, 5.75]

[[extra_hardware]]
id = "top-clip-l"
kind = "black-figure-8-clip"
piece = "rail-front"
at_in = [4.0, 0.375, 23.25]
"""
        (proj / "design.toml").write_text(fixed_toml, encoding="utf8")
        wood.build(proj)
        desc_fixed = records.describe(records.read(proj))
        codes_fixed = {f["code"] for f in desc_fixed["findings"]}
        self.assertNotIn("NARROW_POCKET_HOLE_PAIR", codes_fixed)
        self.assertNotIn("UNFASTENED_WOOD_PART", codes_fixed)
        parts = packet._build_guide(packet.collect(proj), paper=True)["parts"]
        self.assertFalse(any(part.get("advisories") for part in parts))

    def test_cutting_low_yield_orphan_stock_tight_margin_and_packet_alert(self):
        # 1x10 orphan (single 20" board from 48" blank = 41.7% yield)
        # plus 1x2 tight end margin (two 23.75" boards on 48" blank -> < 1" total slack).
        toml = """name = "dfm-cut"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
width_in = 20.0
depth_in = 16.5
height_in = 24.25
material = "pine"
thickness_in = 0.75

[[extra_boards]]
id = "leg-a"
material = "pine"
origin_in = [0.0, 0.0, 0.0]
size_in = [1.5, 0.75, 23.5]
role = "leg"

[[extra_boards]]
id = "leg-b"
material = "pine"
origin_in = [18.5, 0.0, 0.0]
size_in = [1.5, 0.75, 23.5]
role = "leg"

[[extra_boards]]
id = "top-wide"
material = "pine"
origin_in = [0.0, 0.0, 23.5]
size_in = [20.0, 9.25, 0.75]
role = "top"

[[extra_boards]]
id = "top-narrow"
material = "pine"
origin_in = [0.0, 9.25, 23.5]
size_in = [20.0, 7.25, 0.75]
role = "top"

[[extra_hardware]]
id = "clip-1"
kind = "figure-8-clip"
piece = "leg-a"
at_in = [0.75, 0.375, 23.5]

[[extra_hardware]]
id = "clip-2"
kind = "figure-8-clip"
piece = "leg-b"
at_in = [19.25, 0.375, 23.5]
"""
        cut_toml = """kerf_in = 0.125
trim_in = 0.25
board_lengths_in = [48, 72, 96]
sheet_size_in = [96, 48]
rotate = true
currency = "USD"
board_per_m3 = 1800
sheet_each = 28
"""
        proj = _make_project(self.root, "dfm-cut", toml, cut_toml)
        wood.build(proj)
        cut_dir, cut_rep = cutting.build(proj)
        self.assertEqual(cutting.validate(proj), (cut_dir, cut_rep))
        by_code = {w["code"]: w for w in cut_rep.get("warnings", [])}
        self.assertIn("LOW_YIELD_ORPHAN_STOCK", by_code)
        self.assertIn("TIGHT_BOARD_END_MARGIN", by_code)

        # Packet Overview surfaces cut-plan DFM warnings in its Review Findings banner.
        packet_dir, _ = packet.write_packet(proj)
        index_html = (packet_dir / "index.html").read_text(encoding="utf8")
        self.assertIn("Tight total end margin", index_html)
        self.assertIn("Unique board width", index_html)
        self.assertIn("<code>TIGHT_BOARD_END_MARGIN</code>", index_html)
        self.assertIn("data-default-units='in'", index_html)
        self.assertIn("data-project='dfm-cut'", index_html)

    def test_metric_packet_defaults_to_mm_and_scopes_unit_storage_per_project(self):
        proj = _make_project(
            self.root, "metric-bench-test", wood.starter("metric-bench-test", "bench", "mm")
        )
        dest, _ = wood.build(proj)
        cutting.build(proj)
        packet_dir, _ = packet.write_packet(proj)
        index_html = (packet_dir / "index.html").read_text(encoding="utf8")
        self.assertIn("data-default-units='mm'", index_html)
        self.assertIn("data-project='metric-bench-test'", index_html)
        self.assertIn("Units: Metric (mm)", index_html)
        self.assertIn("cad_workshop_units:' + appEl.dataset.project", index_html)
        model_html = (dest / "model.html").read_text(encoding="utf8")
        self.assertIn('let unitMode="mm";', model_html)
        self.assertIn('const pk="cad_workshop_units:"+"metric-bench-test"', model_html)
        cut_html = (packet_dir / "cutting.html").read_text(encoding="utf8")
        self.assertIn('data-default-units="mm"', cut_html)
        asm_html = (packet_dir / "assembly.html").read_text(encoding="utf8")
        self.assertIn("data-default-units='mm'", asm_html)

    def test_panel_captured_in_groove_counts_as_fastened(self):
        def row(pid, origin, span, role="drawer-box"):
            return {
                "id": pid,
                "role": role,
                "x_mm": origin[0],
                "y_mm": origin[1],
                "z_mm": origin[2],
                "span_x_mm": span[0],
                "span_y_mm": span[1],
                "span_z_mm": span[2],
            }

        side = row("drawer-side", (0.0, 0.0, 0.0), (19.05, 300.0, 140.0))
        bottom = row("drawer-bottom", (12.7, 0.0, 6.35), (200.0, 300.0, 6.35))
        groove = {"id": "g1", "piece": "drawer-side", "face": "x+", "kind": "groove"}
        data = {"frame": "explicit"}

        flagged = records.wood_dfm_findings(data, [bottom], [side], [], [])
        unfastened = {
            p for f in flagged if f["code"] == "UNFASTENED_WOOD_PART" for p in f["evidence"]["pieces"]
        }
        self.assertIn("drawer-bottom", unfastened)

        clean = records.wood_dfm_findings(data, [bottom], [side], [groove], [])
        self.assertNotIn("UNFASTENED_WOOD_PART", {f["code"] for f in clean})

    def test_double_front_handle_bolt_warning_detected_and_cleared(self):
        base_toml = """name = "dfm-pull"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
width_in = 16.0
depth_in = 14.0
height_in = 8.0
material = "pine"
thickness_in = 0.75

[[extra_boards]]
id = "drawer-01-front"
material = "pine"
origin_in = [0.0, 0.0, 0.0]
size_in = [16.0, 0.75, 5.5]
role = "drawer-front"

[[extra_boards]]
id = "drawer-01-fb-front"
material = "pine"
origin_in = [1.0, 0.75, 0.5]
size_in = [14.0, 0.75, 3.5]
role = "drawer-box"

[[extra_hardware]]
id = "drawer-01-handle"
kind = "handle"
piece = "drawer-01-front"
at_in = [8.0, 0.0, 2.75]

[[extra_hardware]]
id = "front-screw-l"
kind = "cabinet-screw"
piece = "drawer-01-fb-front"
at_in = [4.0, 1.5, 2.25]
"""
        proj = _make_project(self.root, "dfm-pull", base_toml)
        wood.build(proj)
        codes = {f["code"] for f in records.describe(records.read(proj))["findings"]}
        self.assertIn("DOUBLE_FRONT_HANDLE_BOLT", codes)

        fixed_toml = base_toml + """
[[extra_hardware]]
id = "handle-bolt-l"
kind = "handle-bolt-8-32-1-3-4"
piece = "drawer-01-fb-front"
at_in = [6.125, 1.5, 2.75]
"""
        (proj / "design.toml").write_text(fixed_toml, encoding="utf8")
        wood.build(proj)
        codes_fixed = {f["code"] for f in records.describe(records.read(proj))["findings"]}
        self.assertNotIn("DOUBLE_FRONT_HANDLE_BOLT", codes_fixed)

    def test_screw_on_glue_seam_detected_and_cleared(self):
        def row(pid, origin, span, role):
            return {
                "id": pid,
                "role": role,
                "x_mm": origin[0],
                "y_mm": origin[1],
                "z_mm": origin[2],
                "span_x_mm": span[0],
                "span_y_mm": span[1],
                "span_z_mm": span[2],
            }

        # Laminated leg with seam along y = 19.05.
        leg_a = row("leg-fl-a", (0.0, 0.0, 0.0), (38.1, 19.05, 500.0), "leg")
        leg_b = row("leg-fl-b", (0.0, 19.05, 0.0), (38.1, 19.05, 500.0), "leg")
        apron = row("apron-front", (38.1, 9.525, 100.0), (300.0, 19.05, 50.0), "apron")
        screw_on_seam = {
            "id": "ps1",
            "kind": "pocket-screw-1-1-4",
            "piece": "apron-front",
            "x_mm": 63.5,
            "y_mm": 19.05,
            "z_mm": 125.0,
        }
        flagged = records.wood_dfm_findings({"frame": "explicit"}, [], [leg_a, leg_b, apron], [], [screw_on_seam])
        self.assertIn("SCREW_ON_GLUE_SEAM", {f["code"] for f in flagged})

        # Solid 2x2 leg has no glue seam -> clean.
        solid_leg = row("leg-fl", (0.0, 0.0, 0.0), (38.1, 38.1, 500.0), "leg")
        clean = records.wood_dfm_findings({"frame": "explicit"}, [], [solid_leg, apron], [], [screw_on_seam])
        self.assertNotIn("SCREW_ON_GLUE_SEAM", {f["code"] for f in clean})

    def test_pocket_screw_tip_collision_detected_and_cleared(self):
        def row(pid, origin, span, role):
            return {
                "id": pid,
                "role": role,
                "x_mm": origin[0],
                "y_mm": origin[1],
                "z_mm": origin[2],
                "span_x_mm": span[0],
                "span_y_mm": span[1],
                "span_z_mm": span[2],
            }

        leg = row("leg-fl", (25.4, 25.4, 0.0), (38.1, 38.1, 596.9), "leg")
        apron_f = row("apron-front", (63.5, 31.75, 101.6), (355.6, 19.05, 38.1), "apron")
        apron_l = row("apron-left", (31.75, 63.5, 101.6), (19.05, 292.1, 38.1), "apron")
        ps_f = {"id": "ps-f", "kind": "pocket-screw-1-1-4", "piece": "apron-front", "x_mm": 88.9, "y_mm": 50.8, "z_mm": 120.65}
        ps_l_hit = {"id": "ps-l", "kind": "pocket-screw-1-1-4", "piece": "apron-left", "x_mm": 50.8, "y_mm": 88.9, "z_mm": 120.65}
        flagged = records.wood_dfm_findings({"frame": "explicit"}, [], [leg, apron_f, apron_l], [], [ps_f, ps_l_hit])
        self.assertIn("POCKET_SCREW_TIP_COLLISION", {f["code"] for f in flagged})

        # Stagger Z by 13 mm (~1/2 in) -> clean.
        ps_l_ok = {**ps_l_hit, "z_mm": 133.65}
        clean = records.wood_dfm_findings({"frame": "explicit"}, [], [leg, apron_f, apron_l], [], [ps_f, ps_l_ok])
        self.assertNotIn("POCKET_SCREW_TIP_COLLISION", {f["code"] for f in clean})

    def test_trapped_cross_grain_panel_detected_and_cleared(self):
        def row(pid, origin, span, role):
            return {
                "id": pid,
                "role": role,
                "x_mm": origin[0],
                "y_mm": origin[1],
                "z_mm": origin[2],
                "span_x_mm": span[0],
                "span_y_mm": span[1],
                "span_z_mm": span[2],
            }

        legs = [
            row("leg-fl", (25.4, 25.4, 0.0), (38.1, 38.1, 596.9), "leg"),
            row("leg-fr", (419.1, 25.4, 0.0), (38.1, 38.1, 596.9), "leg"),
            row("leg-rl", (25.4, 355.6, 0.0), (38.1, 38.1, 596.9), "leg"),
            row("leg-rr", (419.1, 355.6, 0.0), (38.1, 38.1, 596.9), "leg"),
        ]
        shelf_f = row("shelf-front", (25.4, 25.4, 139.7), (431.8, 184.15, 19.05), "shelf")
        shelf_r = row("shelf-rear", (25.4, 209.55, 139.7), (431.8, 184.15, 19.05), "shelf")

        def notches(span_v):
            return [
                {"id": "n1", "piece": "shelf-front", "face": "z+", "kind": "notch", "u_mm": 0.0, "v_mm": 0.0, "span_u_mm": 38.1, "span_v_mm": span_v},
                {"id": "n2", "piece": "shelf-front", "face": "z+", "kind": "notch", "u_mm": 393.7, "v_mm": 0.0, "span_u_mm": 38.1, "span_v_mm": span_v},
                {"id": "n3", "piece": "shelf-rear", "face": "z+", "kind": "notch", "u_mm": 0.0, "v_mm": 184.15 - span_v, "span_u_mm": 38.1, "span_v_mm": span_v},
                {"id": "n4", "piece": "shelf-rear", "face": "z+", "kind": "notch", "u_mm": 393.7, "v_mm": 184.15 - span_v, "span_u_mm": 38.1, "span_v_mm": span_v},
            ]

        tight = records.wood_dfm_findings({"frame": "explicit"}, [], [*legs, shelf_f, shelf_r], notches(38.1), [])
        self.assertIn("TRAPPED_CROSS_GRAIN_PANEL", {f["code"] for f in tight})

        relaxed = records.wood_dfm_findings({"frame": "explicit"}, [], [*legs, shelf_f, shelf_r], notches(39.6875), [])
        self.assertNotIn("TRAPPED_CROSS_GRAIN_PANEL", {f["code"] for f in relaxed})
