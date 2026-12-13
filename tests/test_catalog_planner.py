"""Inventory and purchase estimates over private, synthetic snapshots."""

import json
from copy import deepcopy
from datetime import date
from unittest import TestCase

from workshop.catalog.planner import plan


def item(key, category, **dims):
    return {"id": key, "category": category, "name": key, "dimensions": dims}


ITEMS = {
    "board": item("board", "lumber", length_mm=2400, width_mm=90, thickness_mm=38),
    "sheet": item("sheet", "sheet", length_mm=2400, width_mm=1200, thickness_mm=15),
    "hinge": item("hinge", "cabinet"),
    "spool": item("spool", "material"),
}


def need(key="hinge", qty=1, **kwargs):
    return {"id": key, "quantity": qty, "reason": "workshop test", **kwargs}


def lot(name, key="hinge", qty=1, **dims):
    return {
        "id": key,
        "quantity": qty,
        "lot": name,
        "location": "shelf",
        "offcut": bool(dims),
        **dims,
    }


def quote(**fields):
    return {
        "id": "hinge",
        "supplier": "A",
        "part_number": "h10",
        "pack": 10,
        "price": "14.25",
        "date": "2026-01-13",
        "currency": "USD",
        **fields,
    }


class Planner(TestCase):
    def test_read_only_exact_ids_and_combined_packs(self):
        args = (
            ITEMS,
            [need(qty=4), need(qty=10), need("spool")],
            [lot("left", qty=2), lot("right", qty=1), lot("spare", "board", 3)],
            [quote()],
        )
        old = deepcopy(args)
        report = plan(*args, as_of="2026-01-31")
        json.dumps(report, allow_nan=False)
        self.assertEqual(args, old)
        self.assertEqual([line["shortage"] for line in report["lines"]], [1, 10, 1])
        self.assertEqual([line["available"] for line in report["lines"]], [3, 0, 0])
        self.assertEqual(report["unpriced"], ["spool"])
        self.assertEqual(report["subtotal"], "28.50")
        self.assertTrue(any("Partial" in s for s in report["warnings"]))
        self.assertEqual(
            report["purchases"],
            [
                quote()
                | {
                    "shortage": 11,
                    "packs": 2,
                    "quantity": 20,
                    "surplus": 9,
                    "total": "28.50",
                }
            ],
        )

    def test_small_offcuts_before_full_stock(self):
        stock = [
            lot("new", "board"),
            lot("big", "board", length_mm=1000),
            lot("small", "board", 2, length_mm=450),
            lot("short", "board", length_mm=399.99),
        ]
        request = [need("board", 4, length_mm=400)]
        row = plan(ITEMS, request, stock, [])["lines"][0]
        self.assertEqual(
            row["allocations"],
            [
                {"lot": "small", "quantity": 2},
                {"lot": "big", "quantity": 1},
                {"lot": "new", "quantity": 1},
            ],
        )
        self.assertEqual(row["shortage"], 0)
        self.assertEqual(
            plan(ITEMS, [need("board")], stock, [])["lines"][0]["allocations"],
            [{"lot": "new", "quantity": 1}],
        )

    def test_sheet_reassignment_prevents_waste(self):
        # The small rectangle fits either line, the large one only the long line.
        stock = [
            lot("broad", "sheet", 2, length_mm=600, width_mm=300),
            lot("long", "sheet", 2, length_mm=1000, width_mm=200),
            lot("full", "sheet", 5),
        ]
        demand = [
            need("sheet", 2, length_mm=600, width_mm=200),
            need("sheet", 2, length_mm=300, width_mm=300),
        ]
        for lots in [stock, list(reversed(stock))]:
            a, b = plan(ITEMS, demand, lots, [])["lines"]
            self.assertEqual(a["allocations"], [{"lot": "long", "quantity": 2}])
            self.assertEqual(b["allocations"], [{"lot": "broad", "quantity": 2}])

    def test_rotation_is_optional_only_without_grain(self):
        stock = [lot("narrow", "sheet", length_mm=500, width_mm=200)]
        for item_grain, grain, expected in (
            (False, False, 1),
            (True, False, 0),
            (False, True, 0),
        ):
            items = deepcopy(ITEMS)
            items["sheet"]["grain"] = item_grain
            lines = [need("sheet", length_mm=200, width_mm=500, grain=grain)]
            self.assertEqual(
                plan(items, lines, stock, [])["lines"][0]["available"], expected
            )

    def test_dated_packs_currency_and_whole_order(self):
        offers = [
            quote(price="1.25", pack=5, date="2025-11-01"),
            quote(
                price="20.00",
                pack=5,
                supplier="a",
                part_number="H10",
                date="2026-02-01",
            ),
            quote(price="0.01", date="2027-04-01"),
            quote(price="1.99", currency="CAD"),
            quote(price="7.25", pack=2, supplier="B"),
        ]
        old = plan(ITEMS, [need(qty=6)], [], offers, as_of="2026-01-01")
        self.assertEqual(old["subtotal"], "2.50")
        report = plan(ITEMS, [need(qty=6)], [], offers, as_of="2026-02-01")
        self.assertEqual(report["subtotal"], "21.75")
        self.assertEqual(report["purchases"][0]["supplier"], "B")
        self.assertEqual(
            plan(ITEMS, [need()], [], offers, currency="CAD", as_of="2026-03-01")[
                "subtotal"
            ],
            "1.99",
        )
        missing = plan(ITEMS, [need()], [], offers, as_of="2020-01-01")
        self.assertEqual(
            (missing["unpriced"], missing["subtotal"], missing["purchases"]),
            (["hinge"], "0.00", []),
        )

    def test_latest_supplier_spelling_and_pack_override(self):
        offers = [
            quote(pack=5, supplier="North", part_number="h10", price="1.25"),
            quote(
                pack=2,
                supplier="NORTH",
                part_number="H10",
                price="2.50",
                date="2026-01-14",
            ),
        ]
        for history in (offers, list(reversed(offers))):
            outcome = plan(ITEMS, [need(qty=3)], [], history, as_of="2026-01-14")
            self.assertEqual(outcome["subtotal"], "5.00")
            self.assertEqual(outcome["purchases"][0]["supplier"], "NORTH")
            self.assertEqual(outcome["purchases"][0]["part_number"], "H10")

    def test_ties_and_cent_rounding(self):
        offers = [
            quote(pack=4, price="0.665"),
            quote(supplier="B", pack=3, price="0.665"),
            quote(supplier="C", pack=3, price="0.665", date="2026-01-14"),
        ]
        report = plan(ITEMS, [need(qty=9)], [], offers, as_of="2026-02-01")
        order = report["purchases"][0]
        self.assertEqual(
            (order["supplier"], order["packs"], order["surplus"]), ("C", 3, 0)
        )
        self.assertEqual(report["subtotal"], "2.00")

    def test_empty_and_large_counts(self):
        self.assertEqual(plan(ITEMS, [], [], [])["as_of"], date.today().isoformat())
        lines = [need(qty=10**8), need(qty=5)]
        stock = [lot("spares", qty=10**8 + 2), lot("empty", qty=0)]
        report = plan(ITEMS, lines, stock, [])
        self.assertEqual([line["shortage"] for line in report["lines"]], [0, 3])

    def test_rejected_inputs(self):
        for request in [
            need("unknown"),
            need(qty=True),
            need(qty=0),
            need("hinge", length_mm=5),
            need("board", width_mm=30),
            need("board", length_mm=2401),
            need("sheet", length_mm=float("nan")),
            need("sheet", width_mm=1400, length_mm=500, grain=True),
            need("sheet", grain=1),
        ]:
            with self.subTest(line=request), self.assertRaises(ValueError):
                plan(ITEMS, [request], [], [])
        for lots in [
            [lot("dup"), lot("dup", "board")],
            [lot("bad", qty=-1)],
            [lot("bad", "sheet", length_mm=100)],
            [lot("bad", "board", length_mm=3000)],
        ]:
            with self.subTest(lots=lots), self.assertRaises(ValueError):
                plan(ITEMS, [], lots, [])
        for prices in [
            [quote(pack=0)],
            [quote(price="-1")],
            [quote(price=1.2)],
            [quote(date="2025-02-29")],
            [quote(), quote(price="3.25")],
        ]:
            with self.subTest(prices=prices), self.assertRaises(ValueError):
                plan(ITEMS, [need()], [], prices, as_of="2027-01-01")
        for kwargs in [{"currency": "usd"}, {"as_of": "20260101"}, {"as_of": "bad"}]:
            with self.assertRaises(ValueError):
                plan(ITEMS, [need()], [], [], **kwargs)
