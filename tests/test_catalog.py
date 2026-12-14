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
