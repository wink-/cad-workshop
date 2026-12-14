"""Stock packing invariants, real exports, and reproducibility."""

import csv
import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from tests import fixtures
from workshop import cutting
from workshop.cutting.packing import Piece, Rect, boards, sheets, ticks, verify


def table(dest, name):
    with (dest / name).open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


class Packing(unittest.TestCase):
    def test_board_kerf_and_trim_boundaries(self):
        parts = [Piece("b", "pine", 45), Piece("a", "pine", 42)]
        (board,) = boards(parts, [100, 150], 5, 3)
        self.assertEqual(board.w, 100)
        self.assertEqual(board.layouts[1][1].x, 53)
        self.assertEqual(board.offcuts, [])
        verify([board], parts, 3, False)
        self.assertEqual(len(boards(parts, [99], 5, 3)), 2)
        with self.assertRaisesRegex(ValueError, "including trims"):
            boards(parts, [54], 5, 3)
        with self.assertRaisesRegex(ValueError, "kerf"):
            verify([board], parts, 4, False)

    def test_sheet_orientation_and_offcut_balance(self):
        parts = [Piece("a", "oak", 30, 60, "height"), Piece("b", "oak", 20, 30, "none")]
        plan = sheets(parts, (100, 50), 5, 3, True)
        verify(plan, parts, 3, True)
        (stock,) = plan
        self.assertEqual(stock.layouts[0], ("a", Rect(5, 5, 60, 30), True))
        stock.layouts[0] = ("a", stock.layouts[0][1], False)
        with self.assertRaisesRegex(ValueError, "orientation"):
            verify(plan, parts, 3, True)
        for grain, rotate in (("width", True), ("none", False)):
            with self.assertRaisesRegex(ValueError, "grain"):
                sheets([Piece("a", "oak", 30, 60, grain)], (100, 50), 5, 3, rotate)
        self.assertTrue(sheets([parts[0]], (100, 50), 5, 3, False)[0].layouts[0][2])

    def test_exact_sheet_limit(self):
        parts = [Piece("a", "oak", 61, 30), Piece("b", "oak", 26, 30)]
        self.assertEqual(len(sheets(parts, (100, 40), 5, 3, True)), 1)
        self.assertEqual(len(sheets(parts, (100, 40), 5, 4, True)), 2)
        self.assertEqual(ticks(14.12345), 1412345)
        for x in [False, -1, float("nan"), float("inf"), 0.000001]:
            with self.assertRaises(ValueError):
                ticks(x, zero=True)


class Workshop(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cut tests ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def check_balance(self, d, r):
        self.assertEqual(cutting.validate(d.parents[1]), (d, r))
        self.assertAlmostEqual(
            r["gross"],
            r["used"]
            + r["trim_loss"]
            + r["kerf_loss"]
            + r["offcuts"]
            + r["plumb_allowance"],
        )
        self.assertAlmostEqual(
            sum(float(row["cost"]) for row in table(d, "stock.csv")),
            r["estimated_cost"],
        )
        page = (d / "cutting.html").read_text(encoding="utf8")
        labels = (d / "labels.html").read_text(encoding="utf8")
        self.assertEqual(labels.count("<article>"), r["pieces"])
        maps = re.findall(r"<svg .*?</svg>", page)
        self.assertEqual(len(maps), r["stock_count"])
        for fragment in maps:
            ElementTree.fromstring(fragment)

    def test_building_checks_takeoff_and_reserves_plumb_cuts(self):
        f = fixtures.copy_built(self.root, "building", "shed")
        d, r = cutting.build(f)
        self.check_balance(d, r)
        self.assertEqual(r["pieces"], 160)
        self.assertGreater(r["plumb_allowance"], 0)
        rows = table(d, "shop.csv")
        self.assertEqual(len({row["id"] for row in rows}), r["pieces"])
        rafter = next(x for x in rows if x["role"] == "rafter")
        self.assertAlmostEqual(
            float(rafter["x_span_mm"]) - float(rafter["long_mm"]), 69.85
        )
        rec = cutting.records.read(f)
        rec.files["takeoff.csv"] = rec.files["takeoff.csv"].replace(
            b"Timber", b"Spruce"
        )
        with self.assertRaisesRegex(ValueError, "takeoff"):
            cutting.layouts(rec, cutting.options(f, {}))
        (f / "src" / "cutting.toml").write_text("board_lengths_mm = [2000]")
        with self.assertRaisesRegex(ValueError, "board_lengths_mm"):
            cutting.build(f)
        self.assertEqual(list((f / "out").glob("cutting-*")), [d])

    def test_cabinet_prices_checks_and_regeneration(self):
        f = fixtures.copy_built(self.root, "cabinet", "case")
        d, r = cutting.build(f)
        self.check_balance(d, r)
        self.assertEqual((r["pieces"], r["stock_count"]), (8, 2))
        self.assertEqual(len({row["group"] for row in table(d, "stock.csv")}), 2)
        self.assertEqual(
            next(x for x in table(d, "shop.csv") if x["id"] == "left")["rotated_90"],
            "yes",
        )
        second, r2 = cutting.build(f)
        self.assertNotEqual(second, d)
        self.assertEqual(r, r2)
        (second / "shop.csv").write_text("edited")
        with self.assertRaisesRegex(ValueError, "shop.csv"):
            cutting.validate(f)
        (f / "src" / "cutting.toml").write_text(
            'currency="CAD"\nsheet_each=50\n[prices]\n"birch-ply 18 mm"=80'
        )
        d, r = cutting.build(f, kerf_mm=4, trim_mm=3)
        self.assertEqual((r["estimated_cost"], r["currency"]), (130.0, "CAD"))
        self.assertEqual(json.loads((d / "settings.json").read_text())["kerf_mm"], 4)
        self.check_balance(d, r)
        (f / "src" / "cutting.toml").write_text('currency="EUR"')
        with self.assertRaisesRegex(ValueError, "changed"):
            cutting.validate(f)
        (f / "design.toml").write_text((f / "design.toml").read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "Design changed"):
            cutting.build(f)

    def test_invalid_options(self):
        (self.root / "src").mkdir()
        for option in (
            "kerf_mm=-1",
            "trim_mm=nan",
            "rotate=1",
            "sheet_size_mm=[1]",
            "sheet_sizes_mm=[]",
            "sheet_sizes_mm=[[100]]",
            "sheet_sizes_mm=[[-100, 100]]",
            "sheet_sizes_mm=[[100, nan]]",
            "currency=1",
            "sheet_each=-10",
            "spelling_error=5",
        ):
            (self.root / "src" / "cutting.toml").write_text(option)
            with self.assertRaises(ValueError):
                cutting.options(self.root, {})
