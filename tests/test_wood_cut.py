"""Mixed woodworking schedules, stock selection, and purchasing checks."""

import argparse
import csv
import io
import json
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from workshop import cutting
from workshop.cutting.packing import Piece, boards, sheets, verify
from workshop.review.records import Record

BOARDS = """id,material,face_mm,depth_mm,long_mm,short_mm,start_deg,end_deg,role
leg-1,spf,38.1,88.9,800,800,0,0,leg
leg-2,spf,38.1,88.9,800,800,0,0,leg
rail,maple,38.1,88.9,1000,1000,0,0,rail
"""
PANELS = """id,material,thickness_mm,width_mm,height_mm,grain,x_mm,y_mm,z_mm,span_x_mm,span_y_mm,span_z_mm
top,birch-ply,18,1200,700,width,0,0,800,1200,700,18
side,birch-ply,18,450,800,height,0,0,0,18,450,800
"""
HARDWARE = """id,kind,piece,x_mm,y_mm,z_mm,unit_cost
s1,top-screw,top,10,10,800,0.125
s2,top-screw,top,100,10,800,0.125
s3,top-screw,top,20,10,800,0.2
"""


def data(files, name):
    return list(csv.DictReader(io.StringIO(files[name].decode())))


def sample(path, boards=BOARDS, panels=PANELS, hardware=HARDWARE):
    design = b'kind="wood"\ncurrency="USD"\n'
    (path / "design.toml").write_bytes(design)
    return Record(
        path,
        path / "wood-20261212-150000-000000Z",
        {"kind": "wood", "currency": "USD"},
        {},
        {
            "cut-list.csv": boards.encode(),
            "panels.csv": panels.encode(),
            "hardware.csv": hardware.encode(),
            "design.toml": design,
        },
        "fixture",
    )


def header(table):
    return table.splitlines(keepends=True)[0]


class WoodCut(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="wood cut ")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "out").mkdir()
        (self.folder / "src").mkdir()
        self.rec = sample(self.folder)
        self.cfg = cutting.options(self.folder, {})

    def test_rough_lengths_only_extend_known_boards(self):
        files, report = cutting.layouts(self.rec, self.cfg | {"rough_lengths_mm": {"rail": 1020}})
        board = next(row for row in data(files, "shop.csv") if row["id"] == "rail")
        self.assertEqual(float(board["long_mm"]), 1000)
        self.assertEqual(float(board["x_span_mm"]), 1020)
        self.assertAlmostEqual(report["boards"]["rough_allowance"], 0.02)
        self.assertIn(b"rough", files["labels.html"])
        for uid, length in (("top", 1000), ("missing", 2000), ("rail", 999)):
            with self.subTest(uid=uid), self.assertRaises(ValueError):
                cutting.layouts(self.rec, self.cfg | {"rough_lengths_mm": {uid: length}})

    def test_shopping_and_wood_balance(self):
        files, r = cutting.layouts(self.rec, self.cfg)
        self.assertEqual(set(files), set(cutting.WOOD_FILES))
        self.assertEqual(
            (r["format"], r["pieces"], r["stock_count"], r["hardware_count"]),
            ("mixed", 5, 3, 3),
        )
        self.assertNotIn("utilization_percent", r)
        self.assertEqual(self.cfg["sheet_size_mm"], [2438.4, 1219.2])
        self.assertEqual(r["costs"]["sheet"], 84)
        self.assertEqual(r["costs"]["hardware"], 0.45)
        shopping = data(files, "shopping.csv")
        self.assertEqual(len([x for x in shopping if x["category"] == "hardware"]), 2)
        self.assertEqual(
            sum(Decimal(x["cost"]) for x in shopping), Decimal(str(r["estimated_cost"]))
        )
        self.assertAlmostEqual(sum(r["costs"].values()), r["estimated_cost"])
        for kind, unit in (("boards", "m"), ("sheets", "m2")):
            part = r[kind]
            self.assertEqual(part["unit"], unit)
            self.assertAlmostEqual(
                part["gross"],
                part["used"] + part["kerf_loss"] + part["trim_loss"] + part["offcuts"],
            )
        shop = {row["id"]: row for row in data(files, "shop.csv")}
        self.assertEqual(set(shop), {"leg-1", "leg-2", "rail", "side", "top"})
        self.assertEqual(shop["side"]["rotated_90"], "yes")
        self.assertEqual(shop["leg-1"]["stock"], shop["leg-2"]["stock"])
        self.assertNotEqual(shop["leg-1"]["stock"], shop["rail"]["stock"])
        self.assertEqual(files["cutting.html"].count(b"<svg "), r["stock_count"])
        self.assertEqual(files["labels.html"].count(b"<article>"), r["pieces"])
        self.assertEqual((files, r), cutting.layouts(self.rec, self.cfg))

    def test_partial_schedules(self):
        for empty, rec in (
            ("boards", sample(self.folder, boards=header(BOARDS))),
            (
                "sheets",
                sample(self.folder, panels=header(PANELS), hardware=header(HARDWARE)),
            ),
        ):
            files, r = cutting.layouts(rec, self.cfg)
            self.assertEqual(r[empty]["stock_count"], 0)
            self.assertIsNone(r[empty]["utilization_percent"])
            self.assertEqual(len(data(files, "shop.csv")), r["pieces"])
            self.assertEqual(files["cutting.html"].count(b"<svg "), r["stock_count"])
        rec = sample(self.folder, header(BOARDS), header(PANELS), header(HARDWARE))
        with self.assertRaisesRegex(ValueError, "at least one board or panel"):
            cutting.layouts(rec, self.cfg)

    def test_reject_invalid_scheduled_hardware_length(self):
        for value in ("unknown", "NaN", "-1", "0"):
            hardware = (
                "id,kind,piece,x_mm,y_mm,z_mm,unit_cost,length_mm\n"
                f"rail,slide,side,18,200,300,9,{value}\n"
            )
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "length"):
                cutting.layouts(sample(self.folder, hardware=hardware), self.cfg)

    def test_reject_conflicting_pieces_and_prices(self):
        for rec, message in (
            (
                sample(self.folder, boards=BOARDS.replace("leg-1", "top")),
                "Duplicate piece",
            ),
            (
                sample(
                    self.folder, boards=BOARDS.replace("800,800,0,0", "800,800,0,45")
                ),
                "square-ended",
            ),
            (sample(self.folder, hardware=HARDWARE.replace("0.125", "nan")), "price"),
            (
                sample(self.folder, hardware=HARDWARE.replace(",top,", ",missing,")),
                "unknown piece",
            ),
            (
                sample(self.folder, hardware=HARDWARE.replace("s2,", "s1,")),
                "hardware ID",
            ),
        ):
            with self.assertRaisesRegex(ValueError, message):
                cutting.layouts(rec, self.cfg)
        with self.assertRaisesRegex(ValueError, "currencies"):
            cutting.layouts(self.rec, {**self.cfg, "currency": "CAD"})

    def test_price_overrides_and_changed_shopping_file(self):
        (self.folder / "src" / "cutting.toml").write_text(
            'sheet_each = 40\n[prices]\n"spf 38.1 x 88.9 mm"=3\n"maple 38.1 x 88.9 mm"=5\n'
        )
        with patch.object(cutting.records, "read", return_value=self.rec):
            dest, r = cutting.build(self.folder, kerf_mm=4)
            self.assertEqual(cutting.validate(self.folder), (dest, r))
            self.assertEqual(
                r["costs"], {"sheet": 40, "board": 19.51, "hardware": 0.45}
            )
            self.assertEqual(
                json.loads((dest / "settings.json").read_bytes())["kerf_mm"], 4
            )
            (dest / "shopping.csv").write_text("changed")
            with self.assertRaisesRegex(ValueError, "shopping.csv"):
                cutting.validate(self.folder)

    def test_long_blanks_and_cli_verification(self):
        parser = argparse.ArgumentParser()
        cutting.register(parser.add_subparsers())
        record = sample(
            self.folder, boards=BOARDS.replace("1000,1000", "3657.6,3657.6")
        )
        with (
            patch.object(cutting.records, "project", return_value=self.folder),
            patch.object(cutting.records, "read", return_value=record),
        ):

            def invoke(*extra):
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    self.assertEqual(
                        cutting.run(
                            parser.parse_args(["cut", "demo", "--json", *extra])
                        ),
                        0,
                    )
                return json.loads(buffer.getvalue())

            report = invoke("--trim-mm", "7")
            self.assertEqual(report, invoke("--check"))
            purchases = Path(report["directory"]) / "shopping.csv"
            with purchases.open(encoding="utf8", newline="") as stream:
                purchase = next(
                    row
                    for row in csv.DictReader(stream)
                    if row["group"].startswith("maple")
                )
            self.assertEqual(float(purchase["x_mm"]), 4267.2)
            self.assertEqual(purchase["rate_source"], "board_per_m3")
            (self.folder / "src" / "cutting.toml").write_text(
                "board_lengths_mm = [3657.6]"
            )
            with self.assertRaisesRegex(ValueError, "including trims"):
                invoke()
            self.assertEqual(
                list((self.folder / "out").glob("cutting-*")), [purchases.parent]
            )

    def test_search_finds_shorter_purchase_and_respects_trim(self):
        parts = [Piece(str(i), "pine", n) for i, n in enumerate((5, 5, 5, 11, 23))]
        baseline = boards(parts, [24, 30], 1, 1)
        optimized = boards(parts, [24, 30], 1, 1, search=True)
        verify(optimized, parts, 1, False)
        self.assertEqual(sum(s.w for s in baseline), 84)
        self.assertEqual(sum(s.w for s in optimized), 78)
        panels = [
            Piece(str(i), "oak", w, h, "none")
            for i, (w, h) in enumerate(((4, 4), (4, 8), (10, 6)))
        ]
        packed = sheets(panels, (20, 12), 1, 1, True, search=True)
        verify(packed, panels, 1, True)
        self.assertEqual(len(packed), 1)

    def test_partial_sheet_sizes_reduce_waste_and_split_shopping(self):
        small_panels = """id,material,thickness_mm,width_mm,height_mm,grain,x_mm,y_mm,z_mm,span_x_mm,span_y_mm,span_z_mm
back-1,hardboard,6,500,450,none,0,0,0,500,6,450
drawer-side-1,maple-ply,12,450,150,width,0,0,0,12,450,150
drawer-side-2,maple-ply,12,450,150,width,0,0,0,12,450,150
tray-large,birch-ply,18,1800,600,width,0,0,0,1800,600,18
tray-small,birch-ply,18,500,400,width,0,0,0,500,400,18
"""
        rec = sample(
            self.folder,
            boards=header(BOARDS),
            panels=small_panels,
            hardware=header(HARDWARE),
        )
        full_cfg = cutting.options(self.folder, {})
        _, full_r = cutting.layouts(rec, full_cfg)

        (self.folder / "src" / "cutting.toml").write_text(
            'sheet_sizes_mm = [[2438.4, 1219.2], [1219.2, 1219.2], [1219.2, 609.6]]\n'
            '[prices]\n"birch-ply 18 mm" = 84\n"hardboard 6 mm" = 25\n"maple-ply 12 mm" = 70\n',
            encoding="utf8",
        )
        with patch.object(cutting.records, "read", return_value=rec):
            dest, partial_r = cutting.build(self.folder)
            self.assertEqual(cutting.validate(self.folder), (dest, partial_r))

        self.assertGreater(
            partial_r["sheets"]["utilization_percent"],
            full_r["sheets"]["utilization_percent"],
        )
        self.assertLess(partial_r["sheets"]["gross"], full_r["sheets"]["gross"])
        self.assertLess(partial_r["estimated_cost"], full_r["estimated_cost"])

        stock_rows = {row["stock"]: row for row in data(
            {f.name: f.read_bytes() for f in dest.iterdir() if f.is_file()}, "stock.csv"
        )}
        sizes = {(row["group"], float(row["x_mm"]), float(row["y_mm"])) for row in stock_rows.values()}
        self.assertIn(("hardboard 6 mm", 1219.2, 609.6), sizes)
        self.assertIn(("maple-ply 12 mm", 1219.2, 609.6), sizes)
        self.assertIn(("birch-ply 18 mm", 2438.4, 1219.2), sizes)

        with (dest / "shopping.csv").open(encoding="utf8", newline="") as stream:
            shopping = list(csv.DictReader(stream))
        self.assertEqual(
            sum(Decimal(row["cost"]) for row in shopping),
            Decimal(str(partial_r["estimated_cost"])),
        )

    def test_combine_shared_sheets_and_exclude_material(self):
        p1 = self.folder / "wall-a"
        p2 = self.folder / "holder-b"
        for p in (p1, p2):
            (p / "out").mkdir(parents=True)
            (p / "src").mkdir(parents=True)
        rec1 = sample(
            p1,
            boards=header(BOARDS),
            panels="""id,material,thickness_mm,width_mm,height_mm,grain,x_mm,y_mm,z_mm,span_x_mm,span_y_mm,span_z_mm
osb-ref,osb-7-16,11.1125,1219.2,2438.4,none,0,0,0,1219.2,11.1125,2438.4
cleat-1,birch-ply,18.25625,1200,300,width,0,0,0,1200,18.25625,300
""",
            hardware="""id,kind,piece,x_mm,y_mm,z_mm,unit_cost
w1,wall-screw,cleat-1,10,10,10,0.15
o1,osb-nail,osb-ref,10,10,10,0.05
""",
        )
        rec2 = sample(
            p2,
            boards=header(BOARDS),
            panels="""id,material,thickness_mm,width_mm,height_mm,grain,x_mm,y_mm,z_mm,span_x_mm,span_y_mm,span_z_mm
back,birch-ply,18.25625,900,350,width,0,0,0,900,18.25625,350
""",
            hardware="""id,kind,piece,x_mm,y_mm,z_mm,unit_cost
h1,pocket-screw,back,10,10,10,0.08
""",
        )

        def fake_read(folder):
            return rec1 if Path(folder).resolve() == p1.resolve() else rec2

        with patch.object(cutting.records, "read", side_effect=fake_read):
            dest, report = cutting.combine([p1, p2], exclude_materials=["osb-7-16"])

        # Both birch-ply strips nest onto ONE shared 96"x48" sheet (instead of 2 separate sheets + 1 OSB sheet!)
        self.assertEqual(report["sheets"]["stock_count"], 1)
        self.assertEqual(report["excluded_panels"], 1)
        self.assertEqual(report["excluded_materials"], ["osb-7-16"])
        self.assertEqual(report["hardware_count"], 2)
        self.assertEqual([x["name"] for x in report["combined_projects"]], ["wall-a", "holder-b"])
        with (dest / "shop.csv").open(encoding="utf8", newline="") as stream:
            shop_ids = {row["id"] for row in csv.DictReader(stream)}
        self.assertEqual(shop_ids, {"wall-a/cleat-1", "holder-b/back"})

    def test_board_slack_balancing_lifts_tight_margin(self):
        from workshop.cutting.packing import ticks

        def inch(val):
            return ticks(str(Decimal(str(val)) * Decimal("25.4")))

        trim = inch(0.5)  # 1/2 in
        kerf = inch(0.125)  # 1/8 in
        lengths = [inch(48), inch(96)]
        # Mimic bedside-shaker-open 1x6 boards: 4x 19", 1x 11.5", 2x 12" -> 96" + 48".
        # Without balancing, 4x19 + 1x11.5 fills 96" with ~0.125" spare; balancing moves 11.5" to 48".
        pieces = [
            Piece("top-1", "pine-1x6", inch(19)),
            Piece("top-2", "pine-1x6", inch(19)),
            Piece("top-3", "pine-1x6", inch(19)),
            Piece("d-front", "pine-1x6", inch(19)),
            Piece("d-back", "pine-1x6", inch(11.5)),
            Piece("d-left", "pine-1x6", inch(12)),
            Piece("d-right", "pine-1x6", inch(12)),
        ]
        plan = boards(pieces, lengths, trim, kerf, search=True)
        verify(plan, pieces, kerf, False)
        self.assertEqual(sorted(s.w for s in plan), lengths)
        min_offcut = min(s.offcuts[0].w if s.offcuts else 0 for s in plan)
        self.assertGreater(min_offcut, inch(10))

