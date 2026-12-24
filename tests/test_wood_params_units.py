"""Unit tests for [params] expressions, Imperial unit normalization, and cutting defaults."""

import copy
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workshop import core, cutting, packet, wood
from workshop.review import records
from workshop.wood import furniture
from workshop.wood.furniture.cases import cabinet
from workshop.wood.furniture.frame import caster_blocks, frame
from workshop.wood.furniture.stock import Builder
from workshop.wood.params import (
    INCH_MM,
    STOCK_PRESETS,
    normalize,
    resolve_params,
    stock_preset_warnings,
)


def _imperial_workbench_data():
    return {
        "name": "bench",
        "kind": "wood",
        "units": "in",
        "currency": "USD",
        "family": "workbench",
        "material": "birch-ply",
        "width_in": 72,
        "depth_in": 30,
        "height_in": 36,
        "thickness_in": 0.75,
        "frame": {
            "material": "spf",
            "thickness_in": 1.5,
            "width_in": 3.5,
            "inset_in": 1.5,
            "bays": ["drawers", "doors", "shelves"],
            "top_sections": 1,
            "lower_rail_z_in": 4,
        },
        "case": {
            "shelves": 1,
            "doors": 2,
            "drawers": 2,
        },
        "hardware": {},
        "casters": {
            "count": 4,
            "mounted_height_in": 4,
            "plate_in": [2.5, 3.5],
            "load_rating_kg": 150,
            "block_material": "birch-ply",
            "block_thickness_in": 1.5,
            "unit_cost": 15.0,
        },
    }


class ParamResolutionTests(TestCase):
    def test_topological_resolution_and_formulas(self):
        raw = {
            "base": 100,
            "half": "= base / 2",
            "margin": "min(half, 30) + abs(-5)",
            "rounded": "round(base / 3, 2)",
            "floored": "base // 30 + (base % 30)",
            "signed": "-margin + +10",
            "prec": "round(10 / 3, prec_digits)",
            "prec_digits": 1,
        }
        resolved = resolve_params(raw)
        self.assertEqual(resolved["base"], 100.0)
        self.assertEqual(resolved["half"], 50.0)
        self.assertEqual(resolved["margin"], 35.0)
        self.assertEqual(resolved["rounded"], 33.33)
        self.assertEqual(resolved["floored"], 13.0)
        self.assertEqual(resolved["signed"], -25.0)
        self.assertEqual(resolved["prec"], 3.3)

    def test_normalize_params_and_idempotence(self):
        original = {
            "name": "test-bench",
            "kind": "wood",
            "units": "in",
            "params": {
                "w_in": 48,
                "half_w": "= w_in / 2",
            },
            "width_in": "= w_in",
            "depth_in": "= half_w + 6",
            "notes": "leave = untouched",
            "nested": [{"span_in": "= half_w / 2"}],
        }
        snapshot = copy.deepcopy(original)
        norm = normalize(original)
        self.assertEqual(original, snapshot)
        self.assertNotIn("params", norm)
        self.assertEqual(norm["units"], "mm")
        self.assertTrue(norm["_imperial_clearances"])
        self.assertEqual(norm["width_mm"], round(48 * INCH_MM, 6))
        self.assertEqual(norm["depth_mm"], round(30 * INCH_MM, 6))
        self.assertEqual(norm["notes"], "leave = untouched")
        self.assertEqual(norm["nested"][0]["span_mm"], round(12 * INCH_MM, 6))
        self.assertEqual(norm["case"]["back_mm"], 6.35)
        self.assertEqual(norm["case"]["drawer_mm"], 12.7)
        self.assertEqual(norm["hardware"]["reveal_mm"], 1.5875)
        self.assertEqual(norm["hardware"]["hinge_inset_mm"], 88.9)

        norm2 = normalize(norm)
        self.assertEqual(norm2, norm)
        self.assertTrue(norm2["_imperial_clearances"])

    def test_ast_safety_and_cycle_rejection(self):
        with self.assertRaisesRegex(ValueError, "Circular parameter reference"):
            resolve_params({"a": "b + 1", "b": "c * 2", "c": "a - 3"})
        with self.assertRaisesRegex(ValueError, "Circular parameter reference"):
            resolve_params({"self_ref": "self_ref + 1"})

        bad_exprs = [
            "1" * 257,
            "",
            "   ",
            "True + 1",
            "__import__('os')",
            "abs(-1, 2)",
            "round(1.2, ndigits=1)",
            "(1).__class__",
            "2 ** 8",
            "1 / 0",
            "1 // 0",
            "1 % 0",
            "1e309",
            "1e308 * 10",
            "unknown_var + 1",
            "+".join(["1"] * 18),
        ]
        for expr in bad_exprs:
            with self.subTest(expr=expr[:30]):
                with self.assertRaises(ValueError):
                    resolve_params({"x": expr})

        for bad_name in ("1bad", "a-b", "a b", ""):
            with self.assertRaises(ValueError):
                resolve_params({bad_name: 1})

        with self.assertRaises(ValueError):
            resolve_params({f"p{i}": i for i in range(129)})

        with self.assertRaises(ValueError):
            resolve_params({"flag": True})


class ImperialUnitsTests(TestCase):
    def test_nested_list_and_explicit_mm_and_conflicts(self):
        data = {
            "kind": "wood",
            "units": "in",
            "nested_in": [[1, 2], [3.5]],
            "case": {"back_mm": 6, "drawer_in": 0.625},
            "hardware": {"reveal_mm": 2},
        }
        out = normalize(data)
        self.assertEqual(out["nested_mm"], [[25.4, 50.8], [88.9]])
        self.assertEqual(out["case"]["back_mm"], 6)
        self.assertEqual(out["case"]["drawer_mm"], 15.875)
        self.assertEqual(out["hardware"]["reveal_mm"], 2)
        self.assertEqual(out["hardware"]["hinge_inset_mm"], 88.9)

        with self.assertRaisesRegex(ValueError, "Conflicting unit keys"):
            normalize({"kind": "wood", "units": "in", "width_in": 10, "width_mm": 254})

        with self.assertRaises(ValueError):
            normalize({"kind": "wood", "units": "cm", "width_mm": 254})

    def test_joinery_does_not_inject_case_or_hardware(self):
        data = {
            "name": "shelf-dado",
            "kind": "wood",
            "family": "dado",
            "units": "in",
            "width_in": 12,
        }
        out = normalize(data)
        self.assertNotIn("case", out)
        self.assertNotIn("hardware", out)
        self.assertTrue(out["_imperial_clearances"])

    def test_imperial_frame_caster_and_case_clearances(self):
        norm = normalize(_imperial_workbench_data())
        case = furniture.CASES | norm["case"]
        fittings = furniture.FITTINGS | norm["hardware"]
        data = {
            **norm,
            "case": case,
            "hardware": fittings,
            "prices": furniture.PRICES,
        }

        b = Builder(data)
        b.imperial = True
        frame(b, data)
        pieces = {p.id: p for p in b.job.pieces}

        # Caster blocks use 19.05 mm (3/4") margin rather than 20 mm.
        caster_block = pieces["caster-block-front-01"]
        self.assertEqual(
            caster_block.size,
            (
                max(data["frame"]["width_mm"], data["casters"]["plate_mm"][0] + 19.05),
                max(data["frame"]["thickness_mm"], data["casters"]["plate_mm"][1] + 19.05),
                data["casters"]["block_thickness_mm"],
            ),
        )

        # Cabinet clearance inside frame bay uses 1.5875 mm (1/16") instead of 2 mm.
        support = pieces["bay-01-support-front"]
        drawer_side = pieces["bay-01-left"]
        self.assertAlmostEqual(drawer_side.origin[0] - support.origin[0], 1.5875)
        self.assertAlmostEqual(
            pieces["bay-01-right"].origin[0]
            + pieces["bay-01-right"].size[0]
            - (support.origin[0] + support.size[0]),
            -1.5875,
        )

        # Drawers margin = t + 3.175 instead of t + 4.
        drawer_face = pieces["bay-01-drawer-01-face"]
        drawer_floor = pieces["bay-01-drawer-01-floor"]
        self.assertAlmostEqual(
            drawer_floor.origin[2] - drawer_face.origin[2], b.t + 3.175
        )

        # Shelves with doors: setback=76.2, side_gap=1.5875, back_gap=6.35.
        door_shelf = pieces["bay-02-shelf-01"]
        door_side = pieces["bay-02-left"]
        self.assertAlmostEqual(
            door_shelf.origin[0] - (door_side.origin[0] + b.t), 1.5875
        )
        self.assertAlmostEqual(door_shelf.origin[1] - door_side.origin[1], 76.2)
        self.assertAlmostEqual(
            door_side.size[1] - (door_shelf.origin[1] - door_side.origin[1]) - door_shelf.size[1],
            6.35,
        )

        # Shelves without doors: setback=6.35, side_gap=1.5875, back_gap=6.35.
        open_shelf = pieces["bay-03-shelf-01"]
        open_side = pieces["bay-03-left"]
        self.assertAlmostEqual(
            open_shelf.origin[0] - (open_side.origin[0] + b.t), 1.5875
        )
        self.assertAlmostEqual(open_shelf.origin[1] - open_side.origin[1], 6.35)
        self.assertAlmostEqual(
            open_side.size[1] - (open_shelf.origin[1] - open_side.origin[1]) - open_shelf.size[1],
            6.35,
        )

        # Verify metric defaults remain intact when imperial=False.
        metric_norm = copy.deepcopy(data)
        metric_norm["_imperial_clearances"] = False
        b_metric = Builder(metric_norm)
        b_metric.imperial = False
        cabinet(b_metric, "m", "shelves", (0, 0, 0), (600, 500, 700))
        m_pieces = {p.id: p for p in b_metric.job.pieces}
        self.assertAlmostEqual(m_pieces["m-shelf-01"].origin[0] - b_metric.t, 1.0)
        self.assertAlmostEqual(m_pieces["m-shelf-01"].origin[1], 5.0)
        cb_metric = Builder(metric_norm)
        caster_blocks(
            cb_metric, 1500, 700, 38, 88.9, 38.1, metric_norm["casters"], imperial=False
        )
        cb_pieces = {p.id: p for p in cb_metric.job.pieces}
        self.assertAlmostEqual(
            cb_pieces["caster-block-front-01"].size[0],
            max(88.9, metric_norm["casters"]["plate_mm"][0] + 20),
        )

    def test_drawers_accept_scalar_and_mixed_slide_lengths(self):
        norm = normalize(_imperial_workbench_data())
        base_case = furniture.CASES | norm["case"] | {"drawers": 2, "drawer_ratios": []}

        # Scalar slide_length_mm passed directly from furniture.FITTINGS
        scalar_fittings = furniture.FITTINGS | norm["hardware"] | {"slide_length_mm": 400}
        scalar_data = {
            **norm,
            "case": base_case,
            "hardware": scalar_fittings,
            "prices": furniture.PRICES,
        }
        b_scalar = Builder(scalar_data)
        cabinet(b_scalar, "ds", "drawers", (0, 0, 0), (500, 500, 700))
        scalar_slides = [
            f.length_mm for f in b_scalar.job.hardware if f.kind == "slide"
        ]
        self.assertEqual(scalar_slides, [400, 400, 400, 400])

        # Explicit mixed-length list (bottom to top)
        mixed_fittings = furniture.FITTINGS | norm["hardware"] | {"slide_length_mm": [450, 350]}
        mixed_data = {
            **norm,
            "case": base_case,
            "hardware": mixed_fittings,
            "prices": furniture.PRICES,
        }
        b_mixed = Builder(mixed_data)
        cabinet(b_mixed, "dm", "drawers", (0, 0, 0), (500, 500, 700))
        mixed_by_id = {
            f.id: f.length_mm for f in b_mixed.job.hardware if f.kind == "slide"
        }
        self.assertEqual([mixed_by_id[k] for k in sorted(mixed_by_id) if "slide-01" in k], [450, 450])
        self.assertEqual([mixed_by_id[k] for k in sorted(mixed_by_id) if "slide-02" in k], [350, 350])

    def test_build_validate_review_and_packet_with_imperial_params(self):
        with TemporaryDirectory(prefix="wood imp e2e ") as tmp:
            proj = Path(tmp) / "imp-bench"
            proj.mkdir()
            (proj / "design.toml").write_text(
                "\n".join(
                    [
                        'name = "imp-bench"',
                        'kind = "wood"',
                        'family = "workbench"',
                        'units = "in"',
                        'currency = "USD"',
                        'material = "birch-ply"',
                        'width_in = "=w"',
                        'depth_in = 24',
                        'height_in = "=h"',
                        'thickness_in = 0.75',
                        "",
                        "[params]",
                        "w = 36",
                        "h = 30",
                        "",
                        "[frame]",
                        'material = "spf"',
                        "thickness_in = 1.5",
                        "width_in = 3.5",
                        "inset_in = 1.5",
                        'bays = ["shelves"]',
                        "top_sections = 1",
                        "lower_rail_z_in = 4",
                    ]
                ),
                encoding="utf8",
            )
            _, built = wood.build(proj)
            self.assertAlmostEqual(built["size_mm"][0], 36 * INCH_MM)
            wood.validate(proj)
            rec = records.read(proj)
            info = records.describe(rec)
            self.assertAlmostEqual(info["metrics"]["width_mm"], 36 * INCH_MM)
            self.assertAlmostEqual(info["metrics"]["depth_mm"], 24 * INCH_MM)
            self.assertAlmostEqual(info["metrics"]["height_mm"], 30 * INCH_MM)
            bundle = packet.collect(proj)
            self.assertEqual(bundle["project"], "imp-bench")


class CuttingImperialTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cut imperial ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_imperial_wood_defaults_and_in_overrides(self):
        (self.root / "design.toml").write_text(
            'name = "bench"\nkind = "wood"\nunits = "in"\n', encoding="utf8"
        )
        cfg = cutting.options(self.root, {}, kind="wood")
        self.assertEqual(cfg["kerf_mm"], 3.175)
        self.assertEqual(cfg["trim_mm"], 6.35)
        self.assertEqual(cfg["sheet_size_mm"], [2438.4, 1219.2])
        self.assertEqual(cfg["board_lengths_mm"], [2438.4, 3048.0, 3657.6])

        # Also works when kind=None (inferred from design.toml).
        self.assertEqual(cutting.options(self.root, {}), cfg)

        # Metric wood project keeps metric wood.toml defaults.
        (self.root / "design.toml").write_text(
            'name = "bench"\nkind = "wood"\nunits = "mm"\n', encoding="utf8"
        )
        metric_cfg = cutting.options(self.root, {}, kind="wood")
        self.assertEqual(metric_cfg["kerf_mm"], 3.2)
        self.assertEqual(metric_cfg["trim_mm"], 5)

        # src/cutting.toml supports *_in keys and rejects duplicates.
        (self.root / "src").mkdir()
        (self.root / "src" / "cutting.toml").write_text(
            "\n".join(
                [
                    "kerf_in = 0.09375",
                    "trim_in = 0.5",
                    "sheet_size_in = [96, 48]",
                    "sheet_sizes_in = [[96, 48], [48, 48]]",
                    "board_lengths_in = [72, 96, 120]",
                ]
            ),
            encoding="utf8",
        )
        in_cfg = cutting.options(self.root, {}, kind="wood")
        self.assertEqual(in_cfg["kerf_mm"], 2.38125)
        self.assertEqual(in_cfg["trim_mm"], 12.7)
        self.assertEqual(in_cfg["sheet_size_mm"], [2438.4, 1219.2])
        self.assertEqual(
            in_cfg["sheet_sizes_mm"], [[2438.4, 1219.2], [1219.2, 1219.2]]
        )
        self.assertEqual(in_cfg["board_lengths_mm"], [1828.8, 2438.4, 3048.0])
        self.assertFalse(any(k.endswith("_in") for k in in_cfg))

        for bad in (
            "kerf_in = 0.125\nkerf_mm = 3.2\n",
            "trim_in = 0.25\ntrim_mm = 6\n",
            "sheet_size_in = [96, 48]\nsheet_size_mm = [2438.4, 1219.2]\n",
            "sheet_sizes_in = [[96, 48]]\nsheet_sizes_mm = [[2438.4, 1219.2]]\n",
            "board_lengths_in = [96]\nboard_lengths_mm = [2438.4]\n",
            "kerf_in = true\n",
            'sheet_size_in = "bad"\n',
        ):
            (self.root / "src" / "cutting.toml").write_text(bad, encoding="utf8")
            with self.assertRaises(ValueError):
                cutting.options(self.root, {}, kind="wood")

    def test_separate_board_trim_and_sheet_trim(self):
        proj = self.root / "sep-trim"
        proj.mkdir()
        (proj / "src").mkdir()
        (proj / "out").mkdir()
        (proj / "design.toml").write_text(
            "\n".join(
                [
                    'name = "sep-trim"',
                    'kind = "wood"',
                    'family = "workbench"',
                    'frame = "explicit"',
                    'units = "in"',
                    'currency = "USD"',
                    'material = "birch-ply"',
                    "width_in = 96",
                    "depth_in = 48",
                    "height_in = 10",
                    "thickness_in = 0.75",
                    "[[extra_boards]]",
                    'id = "long-rail"',
                    'material = "spf"',
                    "origin_in = [0, 0, 0]",
                    "size_in = [96, 1.5, 3.5]",
                    'role = "base"',
                    "[[extra_panels]]",
                    'id = "full-sheet"',
                    'material = "birch-ply"',
                    "origin_in = [0, 0, 3.5]",
                    "size_in = [96, 48, 0.75]",
                    'role = "top"',
                ]
            ),
            encoding="utf8",
        )
        (proj / "src" / "cutting.toml").write_text(
            "\n".join(
                [
                    "kerf_in = 0.125",
                    "sheet_trim_in = 0.0",
                    "board_trim_in = 0.25",
                    "sheet_size_in = [96, 48]",
                    "board_lengths_in = [96, 120]",
                ]
            ),
            encoding="utf8",
        )
        wood.build(proj)
        dest, rep = cutting.build(proj)
        self.assertEqual(cutting.validate(proj), (dest, rep))
        # Sheet keeps 0 trim (fits 96x48), while 96" board adds 0.25" end trim -> needs 120" stock.
        self.assertEqual(rep["sheets"]["trim_loss"], 0.0)
        self.assertGreater(rep["boards"]["trim_loss"], 0.0)
        self.assertAlmostEqual(rep["boards"]["gross"], 120 * 0.0254, places=4)


class StockPresetTests(TestCase):
    def test_all_presets_exported_and_apply_defaults_and_idempotence(self):
        expected_presets = {
            "us-ply-nominal": (19.05, 12.7, 6.35, 38.1, 88.9),
            "us-ply-23-32": (18.25625, 11.90625, 5.55625, 38.1, 88.9),
            "baltic-birch-18": (18.0, 12.0, 6.0, 38.1, 88.9),
            "metric-18": (18.0, 12.0, 6.0, 40.0, 90.0),
        }
        self.assertEqual(set(STOCK_PRESETS), set(expected_presets))

        for name, (t, drawer, back, frame_t, frame_w) in expected_presets.items():
            for units in ("in", "mm"):
                with self.subTest(preset=name, units=units):
                    raw = {
                        "name": "bench",
                        "kind": "wood",
                        "family": "workbench",
                        "units": units,
                        "stock_preset": name,
                        "frame": {"material": "spf"},
                    }
                    self.assertIn("label", STOCK_PRESETS[name])
                    norm = normalize(raw)
                    self.assertNotIn("stock_preset", norm)
                    self.assertEqual(norm["units"], "mm")
                    self.assertEqual(norm["thickness_mm"], t)
                    self.assertEqual(norm["case"]["drawer_mm"], drawer)
                    self.assertEqual(norm["case"]["back_mm"], back)
                    self.assertEqual(norm["frame"]["thickness_mm"], frame_t)
                    self.assertEqual(norm["frame"]["width_mm"], frame_w)
                    if units == "in":
                        self.assertTrue(norm["_imperial_clearances"])
                        self.assertEqual(norm["hardware"]["reveal_mm"], 1.5875)
                        self.assertEqual(norm["hardware"]["hinge_inset_mm"], 88.9)
                    else:
                        self.assertNotIn("_imperial_clearances", norm)
                        self.assertNotIn("hardware", norm)
                    self.assertEqual(normalize(norm), norm)

        # Does not invent a frame table when absent.
        no_frame = normalize(
            {
                "name": "cab",
                "kind": "wood",
                "family": "shelves",
                "units": "mm",
                "stock_preset": "metric-18",
            }
        )
        self.assertNotIn("frame", no_frame)
        self.assertEqual(no_frame["thickness_mm"], 18.0)

    def test_preset_formula_injection_in_imperial_and_metric(self):
        # Works without a [params] table at all.
        imp = normalize(
            {
                "name": "bench",
                "kind": "wood",
                "units": "in",
                "stock_preset": "us-ply-23-32",
                "width_in": "= 48 - 2 * preset_ply_t",
                "check_drawer_in": "= preset_drawer_t",
                "check_back_in": "= preset_back_t",
                "check_frame_t_in": "= preset_frame_t",
                "check_frame_w_in": "= preset_frame_w",
            }
        )
        self.assertEqual(
            imp["width_mm"], round((48 - 2 * (18.25625 / INCH_MM)) * INCH_MM, 6)
        )
        self.assertEqual(imp["check_drawer_mm"], 11.90625)
        self.assertEqual(imp["check_back_mm"], 5.55625)
        self.assertEqual(imp["check_frame_t_mm"], 38.1)
        self.assertEqual(imp["check_frame_w_mm"], 88.9)

        met = normalize(
            {
                "name": "bench",
                "kind": "wood",
                "units": "mm",
                "stock_preset": "metric-18",
                "params": {"bay": "= 600 - 2 * preset_ply_t"},
                "width_mm": "= bay + preset_frame_t + preset_frame_w",
                "check_drawer_mm": "= preset_drawer_t",
                "check_back_mm": "= preset_back_t",
            }
        )
        self.assertEqual(met["width_mm"], (600.0 - 36.0) + 40.0 + 90.0)
        self.assertEqual(met["check_drawer_mm"], 12.0)
        self.assertEqual(met["check_back_mm"], 6.0)

    def test_user_params_and_field_override_precedence(self):
        norm = normalize(
            {
                "name": "bench",
                "kind": "wood",
                "family": "workbench",
                "units": "in",
                "stock_preset": "us-ply-23-32",
                "thickness_in": 0.72,
                "params": {
                    "preset_ply_t": 0.72,
                    "dado_depth_in": "= preset_ply_t / 2",
                },
                "custom_dado_in": "= dado_depth_in",
                "case": {"drawer_in": 0.5, "back_mm": 6.0},
                "frame": {"thickness_in": 2.0},
            }
        )
        self.assertEqual(norm["thickness_mm"], round(0.72 * INCH_MM, 6))
        self.assertEqual(norm["custom_dado_mm"], round(0.36 * INCH_MM, 6))
        self.assertEqual(norm["case"]["drawer_mm"], 12.7)
        self.assertEqual(norm["case"]["back_mm"], 6.0)
        self.assertEqual(norm["frame"]["thickness_mm"], 50.8)
        self.assertEqual(norm["frame"]["width_mm"], 88.9)

    def test_unset_unknown_and_joinery_preset_handling(self):
        for unset in (None, ""):
            out = normalize(
                {
                    "name": "bench",
                    "kind": "wood",
                    "units": "in",
                    "stock_preset": unset,
                }
            )
            self.assertNotIn("stock_preset", out)
            self.assertNotIn("thickness_mm", out)
            self.assertEqual(out["case"]["drawer_mm"], 12.7)
            self.assertEqual(out["case"]["back_mm"], 6.35)

        for bad in ("unknown-preset", 123, False, True, []):
            with self.assertRaisesRegex(ValueError, "Unknown stock_preset"):
                normalize({"kind": "wood", "units": "in", "stock_preset": bad})

        dado = normalize(
            {
                "name": "shelf-dado",
                "kind": "wood",
                "family": "dado",
                "units": "in",
                "stock_preset": "us-ply-23-32",
                "side_thickness_in": "= preset_ply_t",
            }
        )
        self.assertEqual(dado["side_thickness_mm"], 18.25625)
        self.assertNotIn("thickness_mm", dado)
        self.assertNotIn("case", dado)
        self.assertNotIn("hardware", dado)

    def test_stock_preset_warnings(self):
        solid = dict(units="in", thickness_in=0.75, frame="explicit", material="pine")
        self.assertEqual(stock_preset_warnings(solid), [])
        self.assertIn("23/32", stock_preset_warnings(dict(solid, extra_panels=[dict(material="ply")]))[0])
        # Advisory fires for nominal 3/4 in. with no preset, "", or us-ply-nominal.
        for base in (
            {"units": "in", "thickness_in": 0.75},
            {"units": "in", "stock_preset": "", "thickness_in": 0.75},
            {"units": "in", "stock_preset": "us-ply-nominal", "thickness_in": 0.75},
            {
                "units": "in",
                "stock_preset": "us-ply-nominal",
                "thickness_in": "=preset_ply_t",
            },
            {"units": "in", "stock_preset": "us-ply-nominal"},
        ):
            with self.subTest(base=base):
                warnings = stock_preset_warnings(base)
                self.assertEqual(len(warnings), 1)
                self.assertIn("23/32", warnings[0])
                self.assertIn("us-ply-23-32", warnings[0])

        # No warning when using actual/metric presets, metric units, custom thickness, or missing fields.
        for quiet in (
            {},
            None,
            {"units": "in"},
            {"units": "mm", "thickness_in": 0.75},
            {"units": "in", "thickness_in": 0.71875},
            {"units": "in", "stock_preset": "us-ply-nominal", "thickness_in": 0.72},
            {"units": "in", "stock_preset": "us-ply-23-32", "thickness_in": 0.75},
            {
                "units": "in",
                "stock_preset": "us-ply-23-32",
                "thickness_in": "=preset_ply_t",
            },
            {"units": "in", "stock_preset": "baltic-birch-18"},
            {"units": "in", "stock_preset": "metric-18"},
            {"units": "in", "thickness_in": float("nan")},
            {"units": "in", "thickness_in": True},
        ):
            with self.subTest(quiet=quiet):
                self.assertEqual(stock_preset_warnings(quiet), [])

    def test_wood_build_with_us_ply_23_32_preset(self):
        with TemporaryDirectory(prefix="wood preset e2e ") as tmp:
            proj = Path(tmp) / "preset-bench"
            proj.mkdir()
            (proj / "design.toml").write_text(
                "\n".join(
                    [
                        'name = "preset-bench"',
                        'kind = "wood"',
                        'family = "workbench"',
                        'units = "in"',
                        'currency = "USD"',
                        'material = "birch-ply"',
                        'stock_preset = "us-ply-23-32"',
                        "width_in = 48",
                        'depth_in = "= 24 + preset_ply_t"',
                        "height_in = 34",
                        "",
                        "[frame]",
                        'material = "spf"',
                        "inset_in = 1.5",
                        'bays = ["drawers", "shelves"]',
                        "top_sections = 1",
                        "lower_rail_z_in = 4",
                        "",
                        "[case]",
                        "shelves = 1",
                        "drawers = 2",
                    ]
                ),
                encoding="utf8",
            )
            out_dir, built = wood.build(proj)
            self.assertAlmostEqual(
                built["size_mm"][1], (24 + 18.25625 / INCH_MM) * INCH_MM, places=4
            )
            with (out_dir / "panels.csv").open(encoding="utf8") as fh:
                panels = {row["id"]: row for row in csv.DictReader(fh)}
            with (out_dir / "cut-list.csv").open(encoding="utf8") as fh:
                boards = {row["id"]: row for row in csv.DictReader(fh)}

            self.assertAlmostEqual(float(panels["top-01"]["thickness_mm"]), 18.25625)
            self.assertAlmostEqual(
                float(panels["bay-01-drawer-01-left"]["thickness_mm"]), 11.90625
            )
            self.assertAlmostEqual(float(panels["bay-01-back"]["thickness_mm"]), 5.55625)
            self.assertAlmostEqual(float(boards["post-01-front"]["face_mm"]), 38.1)
            self.assertAlmostEqual(float(boards["post-01-front"]["depth_mm"]), 88.9)
            self.assertAlmostEqual(float(boards["rail-front"]["face_mm"]), 38.1)
            self.assertAlmostEqual(float(boards["rail-front"]["depth_mm"]), 88.9)
            wood.validate(proj)
            rec = records.read(proj)
            info = records.describe(rec)
            self.assertAlmostEqual(info["metrics"]["width_mm"], 48 * INCH_MM)


class WoodStarterUnits(TestCase):
    def test_new_wood_projects_default_to_inches_and_assistant_resolves(self):
        import tomllib

        with TemporaryDirectory(prefix="wood units ") as tmp:
            root = Path(tmp)
            inch = core.new_project("wood", "inch-bench", base=root, family="workbench")
            metric = core.new_project(
                "wood", "metric-bench", base=root, family="workbench", units="mm"
            )
            inch_data = tomllib.loads((inch / "design.toml").read_text(encoding="utf8"))
            metric_data = tomllib.loads(
                (metric / "design.toml").read_text(encoding="utf8")
            )
            self.assertEqual(inch_data["units"], "in")
            self.assertEqual(inch_data["width_in"], 144)
            self.assertEqual(inch_data["stock_preset"], "baltic-birch-18")
            self.assertEqual(inch_data["frame"]["width_in"], 3.5)
            self.assertNotIn("width_mm", inch_data)
            self.assertEqual(metric_data["units"], "mm")
            self.assertEqual(metric_data["width_mm"], 3657.6)
            self.assertEqual(
                normalize(inch_data)["width_mm"], normalize(metric_data)["width_mm"]
            )
            dado = core.new_project("wood", "inch-dado", base=root, family="dado")
            self.assertEqual(core.read_toml(dado / "design.toml")["units"], "in")
            wood.parse(core.read_toml(dado / "design.toml"))

            from workshop.app import assistant, projects

            info = projects.describe(inch)
            self.assertEqual(
                assistant.proposal(info, "set width to 146"), {"width_in": "146"}
            )
            self.assertEqual(
                assistant.proposal(info, "set width_in to 146"), {"width_in": "146"}
            )

            with self.assertRaises(ValueError):
                core.new_project("wood", "bad-units", base=root, units="cm")

    def test_all_wood_families_parse_in_clean_inches_and_mm(self):
        import re
        import tomllib

        in_num = re.compile(r"^\s*[A-Za-z0-9_]+_in\s*=\s*([+-]?\d+(?:\.(\d+))?)")
        with TemporaryDirectory(prefix="wood all families ") as tmp:
            root = Path(tmp)
            for family in wood.FAMILIES:
                with self.subTest(family=family):
                    inch_dir = core.new_project(
                        "wood", f"{family}-in", base=root, family=family
                    )
                    mm_dir = core.new_project(
                        "wood", f"{family}-mm", base=root, family=family, units="mm"
                    )
                    inch_text = (inch_dir / "design.toml").read_text(encoding="utf8")
                    mm_text = (mm_dir / "design.toml").read_text(encoding="utf8")
                    for line in inch_text.splitlines():
                        m = in_num.match(line)
                        if m and m.group(2):
                            self.assertLessEqual(
                                len(m.group(2)),
                                4,
                                f"Expected clean inch literal in {family}: {line}",
                            )
                    inch_data = tomllib.loads(inch_text)
                    mm_data = tomllib.loads(mm_text)
                    self.assertEqual(inch_data["units"], "in")
                    self.assertEqual(mm_data["units"], "mm")
                    wood.parse(inch_data)
                    wood.parse(mm_data)

    def test_cli_new_wood_honors_station_units_and_explicit_override(self):
        import io
        import sys
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from workshop import __main__ as cli, machine

        with TemporaryDirectory(prefix="wood cli units ") as tmp:
            root = Path(tmp)
            (root / "projects").mkdir()

            def run_new(name, station_units, extra=()):
                cfg = machine.defaults()
                cfg["units"] = station_units
                buf = io.StringIO()
                with (
                    patch.object(
                        sys,
                        "argv",
                        ["cad", "new", "wood", name, "--family", "workbench", *extra],
                    ),
                    patch.object(core, "data_root", return_value=root),
                    patch.object(machine, "load", return_value=cfg),
                    redirect_stdout(buf),
                ):
                    cli.main()
                return core.read_toml(root / "projects" / name / "design.toml")

            self.assertEqual(run_new("station-mm", "mm")["units"], "mm")
            self.assertEqual(run_new("station-in", "in")["units"], "in")
            self.assertEqual(
                run_new("override-in", "mm", ("--units", "in"))["units"], "in"
            )
            self.assertEqual(
                run_new("override-mm", "in", ("--units", "mm"))["units"], "mm"
            )
