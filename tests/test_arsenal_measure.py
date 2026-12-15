"""Tests for close-the-loop Hardware Arsenal measurement workflow (`cad arsenal measure`)."""

import argparse
import json
import tomllib
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import arsenal, core
from workshop.arsenal import index, intake, measure, store


def _latch_bookmark_draft():
    return {
        "id": "yuepin-4001-toggle-latch-ss",
        "name": "YUEPIN 4001 stainless pull-action toggle latch",
        "category": "latch",
        "verification": "bookmark",
        "manufacturer": "YUEPIN",
        "model": "4001",
        "solves": "Adjustable draw-latch clamping two panels or modular bench wings across a seam.",
        "tags": ["toggle-latch", "draw-latch", "stainless"],
        "mount": {
            "kind": "two_part_seam",
            "datum": "Origin at latch base centerline on seam, Z=0 at mounting surface",
        },
        "dimensions": {
            "overall_length_mm": 80.0,
            "overall_width_mm": 45.0,
        },
        "missing_for_cad": [
            "base_hole_spacing_mm",
            "catch_hole_spacing_mm",
            "hole_diameter_mm",
            "reach_min_mm",
        ],
        "listings": [
            {
                "retailer": "Amazon",
                "url": "https://www.amazon.com/dp/B07S896GLP",
                "sku": "B07S896GLP",
            }
        ],
    }


def _caster_draft():
    return {
        "id": "vevor-gd-60fd-leveling-caster",
        "name": "VEVOR GD-60FD 2 in ratchet-handle leveling caster",
        "category": "caster",
        "verification": "datasheet",
        "solves": "Retractable leveling caster with ratchet thumb handle for heavy workbenches.",
        "mount": {
            "kind": "4_bolt_rect",
            "datum": "Origin at top-plate center, Z=0 on mounting face",
            "plate_length_mm": 74.0,
            "plate_width_mm": 74.0,
            "hole_spacing_x_mm": 58.0,
            "hole_spacing_y_mm": 58.0,
            "hole_diameter_mm": 6.5,
            "fastener": "M6",
        },
        "dimensions": {
            "wheel_diameter_mm": 50.8,
            "height_rolling_mm": 82.0,
        },
        "missing_for_cad": ["swivel_radius_mm"],
        "evidence": ["Manual spec sheet"],
    }


def _incomplete_caster_bookmark():
    return {
        "id": "mystery-shop-caster",
        "name": "Mystery shop swivel caster",
        "category": "caster",
        "verification": "bookmark",
        "solves": "Unmeasured swivel caster saved from product page for later measurement.",
        "missing_for_cad": ["wheel_diameter_mm", "height_rolling_mm"],
        "links": {"product": ["https://example.com/caster"]},
    }


class ArsenalMeasureTests(TestCase):
    def test_parse_measurement_valid_and_invalid(self):
        self.assertEqual(measure.INCH_MM, 25.4)
        self.assertEqual(measure.parse_measurement(336.5), 336.5)
        self.assertEqual(measure.parse_measurement(2, default_unit="in"), 50.8)
        self.assertEqual(measure.parse_measurement("336.5"), 336.5)
        self.assertEqual(measure.parse_measurement("336.5mm"), 336.5)
        self.assertEqual(measure.parse_measurement("336.5 mm"), 336.5)
        self.assertEqual(measure.parse_measurement("13.25in"), 336.55)
        self.assertEqual(measure.parse_measurement('13.25"'), 336.55)
        self.assertEqual(measure.parse_measurement("13-1/4in"), 336.55)
        self.assertEqual(measure.parse_measurement('13-1/4"'), 336.55)
        self.assertEqual(measure.parse_measurement("13 1/4 in"), 336.55)
        self.assertEqual(measure.parse_measurement("3/4in"), 19.05)
        self.assertEqual(measure.parse_measurement('3/4"'), 19.05)
        self.assertEqual(measure.parse_measurement("1/2", default_unit="in"), 12.7)
        self.assertEqual(measure.parse_measurement("1/2", default_unit="mm"), 0.5)
        self.assertEqual(measure.parse_measurement('3/4"', default_unit="mm"), 19.05)
        self.assertEqual(measure.parse_measurement("25.4mm", default_unit="in"), 25.4)

        for bad in (
            "",
            "   ",
            "0",
            0,
            0.0,
            -5,
            "-5mm",
            "-1/2 in",
            "13-1/0in",
            "13-1/4-1/2",
            "1.5/2",
            "abc",
            "10cm",
            "nan",
            "inf",
            float("nan"),
            float("inf"),
            float("-inf"),
            "0.00001mm",
            True,
            False,
            None,
        ):
            with self.assertRaises(ValueError, msg=f"Expected failure for {bad!r}"):
                measure.parse_measurement(bad)

        with self.assertRaises(ValueError):
            measure.parse_measurement("10", default_unit="cm")

    def test_format_imperial_16th(self):
        self.assertEqual(measure.format_imperial_16th(336.55), '13-1/4"')
        self.assertEqual(measure.format_imperial_16th(336.5), '13-1/4"')
        self.assertEqual(measure.format_imperial_16th(19.05), '3/4"')
        self.assertEqual(measure.format_imperial_16th(25.4), '1"')
        self.assertEqual(measure.format_imperial_16th(1.5875), '1/16"')
        self.assertEqual(measure.format_imperial_16th(10.0), '~3/8"')
        self.assertEqual(measure.format_imperial_16th(25.0), '~1"')

        for bad in (0, -10.0, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                measure.format_imperial_16th(bad)

    def test_measurement_template_personal_only_and_toml_valid(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            intake.commit_draft({"schema": 1, "items": [_latch_bookmark_draft()]}, root)

            tpl = measure.measurement_template(root, "yuepin-4001-toggle-latch-ss")
            self.assertEqual(tpl["id"], "yuepin-4001-toggle-latch-ss")
            self.assertEqual(tpl["current_dimensions"]["overall_length_mm"], 80.0)
            self.assertEqual(tpl["current_dimensions_in"]["overall_length_mm"], '~3-1/8"')
            self.assertIn("cad arsenal measure yuepin-4001-toggle-latch-ss --set", tpl["suggested_command"])
            self.assertIn("--promote", tpl["suggested_command"])

            worksheet = tpl["worksheet_toml"]
            for key in ("base_hole_spacing", "catch_hole_spacing", "hole_diameter", "reach_min"):
                self.assertIn(f"# {key}_mm = ", worksheet)
                self.assertIn(f"# {key}_in = ", worksheet)
            self.assertIn("overall_length_mm = 80", worksheet)
            parsed = tomllib.loads(worksheet)
            self.assertEqual(parsed, {"dimensions": {}})

            # Built-in read-only catalog item must not be treated as editable personal item.
            with self.assertRaises(ValueError):
                measure.measurement_template(root, "kreg-sml-c125-100")

    def test_apply_measurements_set_from_conflict_routing_and_dry_run(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            intake.commit_draft(
                {
                    "schema": 1,
                    "items": [
                        _latch_bookmark_draft(),
                        _caster_draft(),
                        _incomplete_caster_bookmark(),
                    ],
                },
                root,
            )

            # Empty mutation fails unless dry_run is previewing.
            with self.assertRaises(ValueError):
                measure.apply_measurements(root, "yuepin-4001-toggle-latch-ss")
            preview = measure.apply_measurements(
                root, "yuepin-4001-toggle-latch-ss", dry_run=True
            )
            self.assertTrue(preview["dry_run"])
            self.assertEqual(preview["verification"], "bookmark")

            # Conflicting _in and _mm for same base dimension must fail cleanly.
            with self.assertRaises(ValueError):
                measure.apply_measurements(
                    root,
                    "yuepin-4001-toggle-latch-ss",
                    pairs=["base_hole_spacing_mm=16", "base_hole_spacing_in=5/8"],
                )

            # Invalid promotion on incomplete caster bookmark fails in dry_run without writing.
            with self.assertRaises(ValueError):
                measure.apply_measurements(
                    root,
                    "mystery-shop-caster",
                    pairs=["height_rolling_mm=80"],
                    promote=True,
                    dry_run=True,
                )
            hw_before, _ = store.load_workspace(root)
            self.assertEqual(hw_before["mystery-shop-caster"]["dimensions"], {})

            # Dry-run with valid fractional inches and string mm validates without writing.
            dry = measure.apply_measurements(
                root,
                "yuepin-4001-toggle-latch-ss",
                pairs=[
                    'base_hole_spacing_in=5/8"',
                    "catch_hole_spacing_mm=5/8 in",
                    "hole_diameter_mm=4.2",
                ],
                promote=True,
                dry_run=True,
            )
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["verification"], "measured")
            self.assertEqual(dry["added_or_updated_mm"]["base_hole_spacing_mm"], 15.875)
            self.assertEqual(dry["added_or_updated_mm"]["catch_hole_spacing_mm"], 15.875)
            self.assertEqual(dry["added_or_updated_mm"]["hole_diameter_mm"], 4.2)
            self.assertEqual(
                dry["cleared_missing"],
                ["base_hole_spacing_mm", "catch_hole_spacing_mm", "hole_diameter_mm"],
            )
            self.assertEqual(dry["remaining_missing"], ["reach_min_mm"])
            # Confirm disk untouched after dry_run.
            hw_check, _ = store.load_workspace(root)
            self.assertEqual(hw_check["yuepin-4001-toggle-latch-ss"]["verification"], "bookmark")

            # Commit without --promote keeps bookmark tier and records UTC evidence.
            partial = measure.apply_measurements(
                root,
                "yuepin-4001-toggle-latch-ss",
                pairs=["base_hole_spacing_in=5/8"],
                promote=False,
            )
            self.assertFalse(partial["dry_run"])
            self.assertEqual(partial["verification"], "bookmark")
            self.assertTrue(
                any(
                    ev.startswith("Physical tape/caliper measurement recorded on ")
                    for ev in partial["item"]["evidence"]
                )
            )
            self.assertEqual(
                index.search(root, "toggle latch", cad_ready=True, scope="arsenal")["count"], 0
            )

            # Commit via --from TOML (nested + flat + clear_missing) + --set + --promote.
            spec_toml = root / "latch_measure.toml"
            spec_toml.write_text(
                "\n".join(
                    [
                        'evidence = "Mitutoyo digital calipers"',
                        'clear_missing = ["reach_min_mm"]',
                        'catch_hole_spacing_in = "5/8"',
                        "",
                        "[dimensions]",
                        "hole_diameter_mm = 4.2",
                        "",
                        "[mount]",
                        'fastener = "M4"',
                        "",
                        "[properties]",
                        "holding_force_kg = 100.0",
                    ]
                ),
                encoding="utf-8",
            )
            promoted = measure.apply_measurements(
                root,
                "yuepin-4001-toggle-latch-ss",
                spec_file=spec_toml,
                pairs=["overall_length_mm=80.5"],
                promote=True,
            )
            self.assertEqual(promoted["verification"], "measured")
            self.assertEqual(promoted["remaining_missing"], [])
            self.assertEqual(promoted["item"]["mount"]["fastener"], "M4")
            self.assertEqual(promoted["item"]["dimensions"]["overall_length_mm"], 80.5)
            self.assertEqual(promoted["item"]["dimensions"]["catch_hole_spacing_mm"], 15.875)
            self.assertIn("Mitutoyo digital calipers", promoted["item"]["evidence"])
            self.assertEqual(
                index.search(root, "toggle latch", cad_ready=True, scope="arsenal")["count"], 1
            )

            # JSON spec file + conflict across spec_file and --set pairs must fail.
            spec_json = root / "caster_measure.json"
            spec_json.write_text(
                json.dumps(
                    {
                        "dimensions": {"swivel_radius_in": "2-1/8"},
                        "mount": {"hole_diameter_mm": 6.6},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                measure.apply_measurements(
                    root,
                    "vevor-gd-60fd-leveling-caster",
                    spec_file=spec_json,
                    pairs=["swivel_radius_mm=54"],
                )

            # Routing: existing mount key updates mount; invalid mount.* key fails.
            with self.assertRaises(ValueError):
                measure.apply_measurements(
                    root,
                    "vevor-gd-60fd-leveling-caster",
                    pairs=["mount.bogus_field=nope"],
                )
            caster_res = measure.apply_measurements(
                root,
                "vevor-gd-60fd-leveling-caster",
                spec_file=spec_json,
                pairs=["plate_length_in=3"],
                promote=True,
            )
            self.assertEqual(caster_res["verification"], "measured")
            self.assertEqual(caster_res["item"]["dimensions"]["swivel_radius_mm"], 53.975)
            self.assertEqual(caster_res["item"]["mount"]["hole_diameter_mm"], 6.6)
            self.assertEqual(caster_res["item"]["mount"]["plate_length_mm"], 76.2)
            self.assertNotIn("plate_length_mm", caster_res["item"]["dimensions"])
            self.assertEqual(caster_res["remaining_missing"], [])

    def test_cli_measure_subcommand_and_flags(self):
        parser = argparse.ArgumentParser()
        arsenal.register(parser.add_subparsers(dest="command", required=True))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            intake.commit_draft({"schema": 1, "items": [_latch_bookmark_draft()]}, root)
            worksheet_out = root / "out" / "latch.toml"

            with patch.object(core, "data_root", return_value=root):
                # --template --write --json
                args = parser.parse_args(
                    [
                        "arsenal",
                        "measure",
                        "yuepin-4001-toggle-latch-ss",
                        "--template",
                        "--write",
                        str(worksheet_out),
                        "--json",
                    ]
                )
                with redirect_stdout(StringIO()) as out:
                    rc = arsenal.run(args)
                self.assertEqual(rc, 0)
                payload = json.loads(out.getvalue())
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["mode"], "template")
                self.assertTrue(worksheet_out.is_file())
                self.assertIn("base_hole_spacing_in", worksheet_out.read_text(encoding="utf-8"))

                # --template plain text stdout
                args = parser.parse_args(
                    ["arsenal", "measure", "yuepin-4001-toggle-latch-ss", "--template"]
                )
                with redirect_stdout(StringIO()) as out:
                    rc = arsenal.run(args)
                self.assertEqual(rc, 0)
                self.assertIn("[dimensions]", out.getvalue())

                # --write without --template fails
                bad_args = parser.parse_args(
                    [
                        "arsenal",
                        "measure",
                        "yuepin-4001-toggle-latch-ss",
                        "--write",
                        str(worksheet_out),
                        "--set",
                        "hole_diameter_mm=4.2",
                    ]
                )
                with self.assertRaises(ValueError):
                    arsenal.run(bad_args)

                # --dry-run human-readable output
                dry_args = parser.parse_args(
                    [
                        "arsenal",
                        "measure",
                        "yuepin-4001-toggle-latch-ss",
                        "--set",
                        "base_hole_spacing_in=5/8",
                        "--dry-run",
                    ]
                )
                with redirect_stdout(StringIO()) as out:
                    rc = arsenal.run(dry_args)
                self.assertEqual(rc, 0)
                self.assertIn("[dry-run]", out.getvalue())
                self.assertIn("15.875 mm", out.getvalue())

                # Commit with --set, --evidence, --promote, --json
                commit_args = parser.parse_args(
                    [
                        "arsenal",
                        "measure",
                        "yuepin-4001-toggle-latch-ss",
                        "--set",
                        "base_hole_spacing_in=5/8",
                        "--set",
                        "catch_hole_spacing_mm=16.0",
                        "--evidence",
                        "Shop caliper measurement",
                        "--promote",
                        "--json",
                    ]
                )
                with redirect_stdout(StringIO()) as out:
                    rc = arsenal.run(commit_args)
                self.assertEqual(rc, 0)
                committed = json.loads(out.getvalue())
                self.assertTrue(committed["ok"])
                self.assertFalse(committed["dry_run"])
                self.assertEqual(committed["verification"], "measured")
                self.assertIn("Shop caliper measurement", committed["item"]["evidence"])
                self.assertEqual(
                    committed["remaining_missing"],
                    ["hole_diameter_mm", "reach_min_mm"],
                )
