"""End-to-end checks against temporary ledgers, never the user's stock."""

import argparse
import csv
import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from workshop import catalog, core
from workshop.catalog import ledger, records
from workshop.parts.catalog import hardware


class Catalog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private station ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / ".cad" / "catalog.sqlite3"
        self.parser = argparse.ArgumentParser()
        catalog.register(self.parser.add_subparsers(dest="command"))
        self.template = str(core.ROOT / "examples/catalog/local.toml")

    def run_cmd(self, *args):
        return catalog.execute(self.parser.parse_args(["catalog", *args]), self.root)

    def receive(self):
        self.run_cmd(
            "receive",
            "bearing-608",
            "rack-a",
            "--quantity",
            "3",
            "--location",
            "Top shelf",
        )

    def offer(self, price, day, key="bearing-608"):
        self.run_cmd(
            "quote",
            key,
            "--supplier",
            "Example",
            "--part-number",
            "DEMO-608",
            "--price",
            price,
            "--pack",
            "2",
            "--date",
            day,
        )

    def test_existing_generator_values(self):
        found = records.builtin()
        self.assertEqual(
            set(records.CATEGORIES), {r["category"] for r in found.values()}
        )
        for key, fastener in hardware().items():
            self.assertEqual(fastener.normal_mm, found[key]["dimensions"]["normal_mm"])
        self.assertEqual(8, found["bearing-608"]["dimensions"]["bore_mm"])
        self.assertGreaterEqual(sum("part_number" in v for v in found.values()), 30)
        self.assertFalse(self.db.exists())

    def test_search_by_numeric_constraint_and_code(self):
        rows = self.run_cmd(
            "search", "bearing", "--where", "bore_mm>=8", "--where", "outside_mm<24"
        )
        self.assertEqual(["bearing-608"], [r["id"] for r in rows["items"]])
        self.assertEqual(
            "blum-71b3550", self.run_cmd("search", "71b3550")["items"][0]["id"]
        )
        self.assertGreater(
            self.run_cmd("search", "--where", "density_kg_m3<1300")["count"], 0
        )
        for bad in ["bore_mm=nan", "__import__('os')", "outside_mm<=-5", "a==5"]:
            with self.assertRaises(ValueError):
                self.run_cmd("search", "--where", bad)
        self.assertFalse(self.db.exists())

    def test_personal_import_is_private_and_atomic(self):
        duplicate = self.root / "duplicate.toml"
        row = Path(self.template).read_text(encoding="utf8")
        duplicate.write_text(
            row + "\n[[items]]\n" + row.split("[[items]]")[1], encoding="utf8"
        )
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.run_cmd("add", str(duplicate))
        self.assertEqual(0, self.run_cmd("check")["personal_items"])
        self.assertEqual(1, self.run_cmd("add", self.template)["personal_items"])
        self.assertNotIn("bench-spacer-12", records.builtin())
        self.assertTrue(self.run_cmd("show", "bench-spacer-12")["personal"])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.run_cmd("add", self.template)

    def test_reject_invalid_records(self):
        base = core.read_toml(Path(self.template))["items"][0]
        for change in [
            {"dimensions": {"width_in": 4}},
            {"id": "../bad"},
            {"dimensions": {"width_mm": True}},
            {"dimensions": {"bore_mm": float("nan")}},
            {"notes": ""},
            {"supplier": "vendor"},
            {"category": "lumber"},
            {"properties": {"height_mm": 2}},
            {"foo": "bar"},
            {"grain": True},
            {"category": "material"},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                records.validate({**base, **change})

    def test_balances_and_audit(self):
        self.receive()
        with self.assertRaises(ValueError):
            self.receive()
        for bad in ("0", "4", "-1"):
            with self.assertRaises(ValueError):
                self.run_cmd("use", "rack-a", "--quantity", bad, "--reason", "Fixture")
        self.assertEqual(1, self.run_cmd("search", "--available")["count"])
        self.run_cmd("use", "rack-a", "--quantity", "3", "--reason", "Fixture")
        self.assertEqual([], self.run_cmd("inventory")["lots"])
        full = self.run_cmd("inventory", "bearing-608", "--all")
        self.assertEqual(0, full["lots"][0]["quantity"])
        self.assertEqual([3, 3], [r["data"]["quantity"] for r in full["movements"]])
        self.assertEqual(
            [], self.run_cmd("inventory", "bearing-625", "--all")["movements"]
        )

    def test_two_debits_cannot_spend_the_same_lot(self):
        self.receive()

        def debit(_):
            try:
                self.run_cmd("use", "rack-a", "--quantity", "2", "--reason", "job")
                return True
            except ValueError as exc:
                self.assertIn("Insufficient", str(exc))
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual([False, True], sorted(pool.map(debit, range(2))))
        self.assertEqual(1, self.run_cmd("inventory")["lots"][0]["quantity"])

    def test_offcuts_remain_size_bound(self):
        cmd = [
            "receive",
            "birch-ply-18-4x8",
            "offcut-a",
            "--location",
            "Cart",
            "--length-mm",
            "900",
        ]
        for extra in [[], ["--width-mm", "5000"], ["--width-mm", "nan"]]:
            with self.assertRaises(ValueError):
                self.run_cmd(*cmd, *extra)
        self.run_cmd(*cmd, "--width-mm", "620")
        result = self.run_cmd(
            "estimate", cmd[1], "--length-mm", "850", "--width-mm", "610", "--grain"
        )
        self.assertEqual(1, result["lines"][0]["available"])
        self.assertEqual([cmd[1]], self.run_cmd("estimate", cmd[1])["unpriced"])
        with self.assertRaises(ValueError):
            self.run_cmd("receive", "pla", "abc", "--location", "Shelf")

    def test_latest_eligible_price_and_non_mutating_plans(self):
        self.receive()
        self.offer("4.75", "2026-03-01")
        self.offer("3.25", "2026-01-01")
        before = self.run_cmd("check")
        for day, expected in [("2026-02-01", "6.50"), ("2026-03-01", "9.50")]:
            result = self.run_cmd(
                "estimate", "bearing-608", "--quantity", "6", "--as-of", day
            )
            self.assertEqual(expected, result["subtotal"])
            self.assertEqual(1, result["purchases"][0]["surplus"])
        self.assertEqual(before, self.run_cmd("check"))
        self.assertEqual(
            "4.75", self.run_cmd("history", "bearing-608")["prices"][0]["price"]
        )
        self.assertEqual(
            ["bearing-608"],
            self.run_cmd(
                "estimate", "bearing-608", "--quantity", "8", "--currency", "EUR"
            )["unpriced"],
        )

    def test_invalid_quotes_and_conflicts(self):
        self.offer("4.75", "2026-02-01")
        for bad in ["-1", "0", "3.565", "nan", "1,500"]:
            with self.assertRaises(ValueError):
                self.offer(bad, "2026-02-02")
        for day, key in [
            ("2026-02-29", "bearing-608"),
            ("2026-02-01", "bearing-608"),
            ("2026-02-02", "bearing-625"),
        ]:
            with self.assertRaises(ValueError):
                self.offer("5.00", day, key)
        self.assertEqual(1, self.run_cmd("check")["quotes"])

    def test_snapshot_roundtrip_no_overwrite(self):
        self.receive()
        self.run_cmd("add", self.template)
        self.offer("1.23", "2025-04-11")
        self.run_cmd("use", "rack-a", "--reason", "Example")
        backup = self.run_cmd("backup")
        expected = self.run_cmd("check")
        cmd = ["restore", backup["file"], "--sha256", backup["sha256"]]
        with self.assertRaisesRegex(ValueError, "empty station"):
            self.run_cmd(*cmd)
        self.root = self.root / "second station"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.run_cmd(*cmd[:-1], "0" * 64)
        self.assertEqual(expected, self.run_cmd(*cmd))
        self.assertEqual(expected, self.run_cmd("check"))

    def test_snapshot_cannot_redirect_stock(self):
        self.receive()
        path = Path(self.run_cmd("backup")["file"])
        data = json.loads(path.read_bytes())
        data["events"][0]["data"]["id"] = "bearing-625"
        path.write_text(json.dumps(data), encoding="utf8")
        self.root = self.root / "second station"
        with self.assertRaisesRegex(ValueError, "references"):
            self.run_cmd(
                "restore",
                str(path),
                "--sha256",
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        self.assertEqual(0, self.run_cmd("check")["active_lots"])

    def test_retailer_history_and_estimates(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        plain = self.run_cmd(
            "quote",
            "bearing-608",
            "--supplier",
            "Example",
            "--part-number",
            "DEMO-608",
            "--price",
            "7.00",
            "--pack",
            "2",
            "--date",
            "2026-01-01",
        )
        self.assertEqual(["quote"], list(plain))
        before = self.run_cmd("check")
        legacy = self.run_cmd("listings")["listings"][0]
        self.assertEqual("unknown", legacy["availability"])
        self.assertEqual("7.00", legacy["latest_prices"]["USD"]["price"])
        self.assertEqual(before, self.run_cmd("check"))
        sku = ["bearing-608", "--supplier", "Second", "--part-number", "DEMO-608"]
        url = "https://example.org/product/608"
        quoted = self.run_cmd(
            "quote",
            *sku,
            "--date",
            "2026-01-02",
            "--price",
            "4.00",
            "--availability",
            "available",
            "--url",
            url,
        )
        self.assertEqual(["quote", "listing"], list(quoted))
        self.assertEqual("available", quoted["listing"]["availability"])
        self.assertEqual(url, quoted["listing"]["url"])
        self.run_cmd("listing", *sku, "--date", "2026-01-05", "--availability", "unavailable")
        self.run_cmd("listing", *sku, "--date", "2026-01-03", "--model", "ABC")
        self.run_cmd("listing", *sku, "--date", "2026-01-04", "--availability", "available")
        self.assertEqual(2, len(self.run_cmd("show", "bearing-608")["listings"]))
        self.assertEqual(4, len(self.run_cmd("history", "bearing-608")["observations"]))
        with patch.object(core, "data_root", return_value=self.root):
            buf = StringIO()
            with redirect_stdout(buf):
                catalog.run(self.parser.parse_args(["catalog", "show", "bearing-608"]))
            shown = buf.getvalue().splitlines()
        self.assertIn("  Listings:", shown)
        self.assertTrue(any(f"Second DEMO-608: ABC  unavailable  2026-01-05  {url}" in line for line in shown))
        self.assertTrue(all(line == line.rstrip() for line in shown))
        args = ["estimate", "bearing-608", "--quantity", "3"]
        buy = self.run_cmd(*args, "--as-of", "2026-01-04")["purchases"][0]
        self.assertEqual(("12.00", url, "ABC"), (buy["total"], buy["url"], buy["model"]))
        single = self.run_cmd(
            "estimate", "bearing-608", "--supplier", "SECOND", "--as-of", "2026-01-03"
        )
        self.assertEqual("4.00", single["subtotal"])
        self.assertEqual("SECOND", single["supplier"])
        self.assertIn("Restricted to supplier SECOND.", single["warnings"])
        with self.assertRaises(ValueError):
            self.run_cmd("estimate", "bearing-608", "--supplier", "")
        missing = self.run_cmd("estimate", "bearing-608", "--supplier", "Missing")
        self.assertEqual("Missing", missing["supplier"])
        self.assertEqual(["bearing-608"], missing["unpriced"])
        self.assertIn(
            "Restricted to supplier Missing (no matching listings recorded).",
            missing["warnings"],
        )
        later = self.run_cmd(*args, "--as-of", "2026-01-05")
        self.assertEqual("14.00", later["subtotal"])
        self.assertEqual(2, len(later["listings"]))
        self.assertEqual(["bearing-608"], self.run_cmd(
            *args, "--as-of", "2026-01-05", "--supplier", "Second")["unpriced"])
        self.assertEqual(0, self.run_cmd("check")["active_lots"])

    def test_listing_validation_and_restore(self):
        args = ["bearing-608", "--supplier", "Retail", "--part-number", "A"]
        before = self.run_cmd("check")
        for options in (["--url", "javascript:alert(1)"], ["--url", "https://user" + "@example.org"]):
            with self.assertRaises(ValueError):
                self.run_cmd("quote", *args, "--price", "4.00", *options)
        self.assertEqual(before, self.run_cmd("check"))
        self.run_cmd("listing", *args, "--availability", "unavailable", "--model", "=X")
        with self.assertRaises(ValueError):
            self.run_cmd("quote", "bearing-625", *args[1:], "--price", "3.00")
        backup = self.run_cmd("backup")
        restored = ledger.load(self.root / "copy.sqlite3", records.builtin(),
                               restore=ledger.read_snapshot(backup["file"], backup["sha256"]))
        self.assertEqual(catalog.summary(restored), self.run_cmd("check"))
        self.assertEqual("unavailable", restored.products()[("retail", "a")]["availability"])
        report = Path(self.run_cmd("report")["file"])
        html = report.read_text(encoding="utf8")
        self.assertIn("data.default_unit", html)
        self.assertNotIn("D.default_unit", html)
        self.assertIn("Retailer listings", html)
        with report.with_name("listings.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual("'=X", next(csv.DictReader(f))["model"])

    def test_report_and_example_isolation(self):
        self.run_cmd(
            "receive",
            "bearing-625",
            "hidden",
            "--location",
            "=private</script><script>",
        )
        before = self.run_cmd("check")
        shown = self.run_cmd("report")
        path = Path(shown["file"])
        self.assertNotIn("private</script>", path.read_text(encoding="utf8"))
        with path.with_name("inventory.csv").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            self.assertTrue(next(csv.DictReader(f))["location"].startswith("'="))
        sample = catalog.execute(argparse.Namespace(command="example"), self.root)
        self.assertNotIn("=private", Path(sample["file"]).read_text(encoding="utf8"))
        self.assertEqual("18.85", sample["estimate"]["subtotal"])
        self.assertEqual(before, self.run_cmd("check"))

    def test_reference_drift_before_use(self):
        self.receive()
        items = records.builtin()
        items["bearing-608"]["dimensions"]["bore_mm"] = 12
        with self.assertRaisesRegex(ValueError, "changed"):
            ledger.load(self.db, items)

    def test_shop_fixture_hardware_entries_present_and_annotated(self):
        found = records.builtin()
        expected = (
            "folding-bracket-16",
            "folding-bracket-20",
            "folding-bracket-24",
            "caster-swivel-lock-3in",
            "caster-swivel-lock-4in",
            "paddle-switch-15a-dual",
        )
        for uid in expected:
            self.assertIn(uid, found)
            notes = found[uid]["notes"].lower()
            self.assertIn("verify", notes)
            self.assertIn("hole pattern", notes)
        self.assertEqual(found["caster-swivel-lock-3in"]["dimensions"]["mounted_height_mm"], 101.6)
        self.assertEqual(found["caster-swivel-lock-4in"]["dimensions"]["mounted_height_mm"], 127)
        self.assertEqual(found["folding-bracket-20"]["dimensions"]["arm_length_mm"], 508)
        self.assertEqual(found["paddle-switch-15a-dual"]["properties"]["rated_current_a"], 15)

    def test_imperial_board_and_sheet_library_entries_and_uniqueness(self):
        found = records.builtin()
        # Representative English-unit 1x S4S boards, framing lumber, and imperial sheets
        expected = {
            "pine-1x2-4ft": (1219.2, 38.1, 19.05),
            "pine-1x4-6ft": (1828.8, 88.9, 19.05),
            "pine-1x8-6ft": (1828.8, 184.15, 19.05),
            "pine-1x10-4ft": (1219.2, 234.95, 19.05),
            "poplar-1x6-8ft": (2438.4, 139.7, 19.05),
            "oak-1x12-12ft": (3657.6, 285.75, 19.05),
            "walnut-1x8-8ft": (2438.4, 184.15, 19.05),
            "maple-1x4-8ft": (2438.4, 88.9, 19.05),
            "spf-2x4-4ft": (1219.2, 88.9, 38.1),
            "spf-2x10-12ft": (3657.6, 234.95, 38.1),
            "spf-4x4-8ft": (2438.4, 88.9, 88.9),
            "birch-ply-23-32in-4x8": (2438.4, 1219.2, 18.25625),
            "plywood-3-4in-2x4": (1219.2, 609.6, 19.05),
            "hardboard-1-4in-2x2": (609.6, 609.6, 6.35),
            "mdf-1-2in-2x4": (1219.2, 609.6, 12.7),
        }
        for uid, (length, width, thickness) in expected.items():
            self.assertIn(uid, found)
            dims = found[uid]["dimensions"]
            self.assertEqual(
                (dims["length_mm"], dims["width_mm"], dims["thickness_mm"]),
                (length, width, thickness),
            )
        # No finish board should collide with maple-2p5x0p75-8ft or claim the framing timber tag
        self.assertNotIn("maple-1x3-8ft", found)
        self.assertIn("maple-2p5x0p75-8ft", found)
        seen_stock = set()
        seen_timber = set()
        for uid, item in found.items():
            if item["category"] not in records.STOCK:
                continue
            dims = item["dimensions"]
            sig = (
                item["category"],
                item["tags"][0],
                dims["length_mm"],
                dims["width_mm"],
                dims["thickness_mm"],
            )
            self.assertNotIn(sig, seen_stock, f"Duplicate stock signature on {uid}")
            seen_stock.add(sig)
            if "timber" in item["tags"]:
                t_sig = (dims["length_mm"], dims["width_mm"], dims["thickness_mm"])
                self.assertNotIn(t_sig, seen_timber, f"Duplicate timber signature on {uid}")
                seen_timber.add(t_sig)

    def test_imperial_search_filters_and_inch_offcut_cli(self):
        # Fractional, mixed-fraction, decimal inch, and foot filters
        pine_1x8 = self.run_cmd(
            "search", "pine", "--category", "lumber", "--where", "width_in=7-1/4", "--where", "thickness_in=3/4"
        )
        self.assertEqual(
            {r["id"] for r in pine_1x8["items"]},
            {"pine-1x8-4ft", "pine-1x8-6ft", "pine-1x8-8ft", "pine-1x8-10ft", "pine-1x8-12ft"},
        )
        long_2x10 = self.run_cmd(
            "search", "spf", "--category", "lumber", "--where", "width_in=9.25", "--where", "length_ft>=14"
        )
        self.assertEqual(
            {r["id"] for r in long_2x10["items"]},
            {"spf-2x10-14ft", "spf-2x10-16ft"},
        )
        ply_23_32 = self.run_cmd(
            "search", "birch-ply", "--category", "sheet", "--where", "thickness_in=23/32"
        )
        self.assertEqual(
            {r["id"] for r in ply_23_32["items"]},
            {"birch-ply-23-32in-2x2", "birch-ply-23-32in-2x4", "birch-ply-23-32in-4x8"},
        )
        for bad in ["width_in=3/0", "width_in=-1", "width_in=1-2/0", "length_ft=nan"]:
            with self.assertRaises(ValueError):
                self.run_cmd("search", "--where", bad)

        # Inch offcut receipt & estimate, plus mutual-exclusion check
        with self.assertRaises(ValueError):
            self.run_cmd(
                "receive",
                "pine-1x8-8ft",
                "offcut-bad",
                "--location",
                "Rack",
                "--length-mm",
                "900",
                "--length-in",
                "36",
            )
        self.run_cmd(
            "receive",
            "birch-ply-23-32in-4x8",
            "offcut-in",
            "--location",
            "Rack 3",
            "--length-in",
            "36-1/2",
            "--width-in",
            "24",
        )
        lot = self.run_cmd("inventory", "birch-ply-23-32in-4x8")["lots"][0]
        self.assertEqual(lot["length_mm"], 927.1)
        self.assertEqual(lot["width_mm"], 609.6)
        est = self.run_cmd(
            "estimate",
            "birch-ply-23-32in-4x8",
            "--length-in",
            "36",
            "--width-in",
            "23-1/2",
            "--grain",
        )
        self.assertEqual(est["lines"][0]["available"], 1)

    def test_imperial_text_display_formatters(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        with patch.object(core, "data_root", return_value=self.root):
            buf = StringIO()
            with redirect_stdout(buf):
                catalog.run(
                    self.parser.parse_args(
                        ["catalog", "show", "pine-1x8-6ft", "--units", "in"]
                    )
                )
            text = buf.getvalue()
            self.assertIn("Dimensions (in):", text)
            self.assertIn("72 in", text)
            self.assertIn("7-1/4 in", text)
            self.assertIn("3/4 in", text)

            buf2 = StringIO()
            with redirect_stdout(buf2):
                catalog.run(
                    self.parser.parse_args(
                        [
                            "catalog",
                            "search",
                            "pine-1x8-6ft",
                            "--units",
                            "in",
                        ]
                    )
                )
            self.assertIn("[72 × 7-1/4 × 3/4 in]", buf2.getvalue())
