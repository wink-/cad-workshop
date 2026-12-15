"""Tests for curated hardware arsenal schema, intake, FTS5 search, and opt-in MCP tools."""

import argparse
import json
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workshop import arsenal, core
from workshop.arsenal import index, intake, schema, store
from workshop.review import server


def _unpack(reply):
    if reply["isError"]:
        raise AssertionError(reply)
    return json.loads(reply["content"][0]["text"])


def _caster_draft():
    return {
        "id": "vevor-gd-60fd-leveling-caster",
        "name": "VEVOR GD-60FD 2 in ratchet-handle leveling caster",
        "category": "caster",
        "verification": "datasheet",
        "manufacturer": "VEVOR",
        "model": "GD-60FD",
        "series": "GD-60FD",
        "solves": "Retractable leveling caster with ratchet thumb handle for heavy rolling workbenches.",
        "tags": ["leveling-caster", "retractable", "ratchet-handle", "workbench", "heavy-duty"],
        "requires": ["flat-pad-74x74mm", "side-handle-clearance"],
        "best_for": ["heavy-workbench", "shop-machine"],
        "not_for": ["thin-sheet-metal-without-backing"],
        "mount": {
            "kind": "4_bolt_rect",
            "datum": "Origin at top-plate center, Z=0 on mounting face, wheel extends -Z",
            "plate_length_mm": 74.0,
            "plate_width_mm": 74.0,
            "hole_spacing_x_mm": 58.0,
            "hole_spacing_y_mm": 58.0,
            "hole_diameter_mm": 6.5,
            "fastener": "M6",
            "included_hardware": "4x M6 screw, washer, nut per caster",
        },
        "dimensions": {
            "wheel_diameter_mm": 50.8,
            "wheel_width_mm": 25.0,
            "height_rolling_mm": 82.0,
            "height_leveled_max_mm": 95.0,
        },
        "properties": {
            "load_rating_per_unit_kg": 125.0,
            "pack_quantity": 4,
            "swivel_deg": 360,
            "wheel_material": "nylon",
            "brake_type": "leveling-foot",
        },
        "missing_for_cad": ["swivel_radius_mm", "ratchet_handle_clearance_mm"],
        "caveats": [
            "Headline 1100 lbs capacity is for a set of 4 (125 kg per caster).",
            "Reserve side corner clearance for turning the ratchet handle.",
        ],
        "links": {
            "product": [
                "https://www.vevor.com/leveling-caster-c_10475/vevor-leveling-casters-p_010204315823?adp=gmc&srsltid=TRACK123"
            ]
        },
        "evidence": [
            "GD-60FD manual: 74x74 mm plate, 58x58 mm centers, 4x 6.5 mm holes",
            "Spec: 50.8 mm wheel, 82-95 mm height, 1100 lbs per 4-pack",
        ],
    }


def _hinge_draft():
    return {
        "id": "blum-compact-blumotion-face-frame",
        "name": "Blum COMPACT BLUMOTION 105 deg face-frame overlay hinge",
        "category": "hinge",
        "verification": "datasheet",
        "manufacturer": "Blum",
        "series": "COMPACT BLUMOTION",
        "variant_axis": "overlay_mm",
        "variant_value": "12.7",
        "solves": "One-piece soft-close concealed hinge for face-frame cabinet doors.",
        "tags": ["face-frame", "soft-close", "concealed", "cup-hinge", "overlay"],
        "requires": ["face-frame-cabinet"],
        "best_for": ["face-frame-cabinet-doors"],
        "not_for": ["frameless-cabinet"],
        "mount": {
            "kind": "cup_hinge",
            "datum": "Origin at 35 mm cup center on door back face",
        },
        "dimensions": {
            "cup_diameter_mm": 35.0,
            "cup_depth_mm": 11.0,
            "boring_distance_mm": 3.0,
            "overlay_mm": 12.7,
        },
        "properties": {
            "opening_angle_deg": 105,
            "soft_close": True,
            "mount_context": "face-frame",
        },
        "missing_for_cad": ["screw_centers_mm"],
        "links": {
            "product": [
                "https://www.rockler.com/blumreg-compact-soft-close-blumotion-overlay-hinges-for-face-frame-hinges"
            ]
        },
        "evidence": ["Blum spec: 35 mm cup, 3 mm boring distance, 11 mm cup depth for 105 deg"],
    }


def _latch_bookmark_draft():
    return {
        "id": "yuepin-4001-toggle-latch-ss",
        "name": "YUEPIN 4001 stainless pull-action toggle latch",
        "category": "latch",
        "verification": "bookmark",
        "manufacturer": "YUEPIN",
        "model": "4001",
        "series": "GH-4001",
        "solves": "Adjustable draw-latch clamping two panels or modular bench wings across a seam.",
        "tags": ["toggle-latch", "draw-latch", "stainless", "modular-wings", "clamp"],
        "requires": ["two-edge-seam"],
        "best_for": ["detachable-workbench-wings", "enclosure-lids"],
        "not_for": ["precision-dowel-alignment-alone"],
        "mount": {
            "kind": "two_part_seam",
            "datum": "Origin at latch base centerline on seam, Z=0 at mounting surface",
        },
        "dimensions": {
            "overall_length_mm": 80.0,
            "overall_width_mm": 45.0,
            "overall_height_mm": 15.0,
        },
        "properties": {
            "holding_force_kg": 100.0,
            "latch_style": "toggle-pull",
            "adjustable_reach": True,
        },
        "missing_for_cad": [
            "base_hole_spacing_mm",
            "catch_hole_spacing_mm",
            "hole_diameter_mm",
            "reach_min_mm",
            "reach_max_mm",
        ],
        "caveats": ["GH-4001 clones vary 1-2 mm; verify hole spacing on physical parts before drilling."],
        "links": {
            "inspiration": [
                {
                    "url": "https://www.youtube.com/watch?v=MwGb4NK42O4&list=PLjtH1iIiftL3CP6_4_8VOwe5i9srRukdl&index=17",
                    "note": "Used to latch detachable workbench wings edge-to-edge",
                }
            ]
        },
        "listings": [
            {
                "retailer": "Amazon",
                "url": "https://www.amazon.com/YUEPIN-Toggle-Stainless-Holding-Capacity/dp/B07S896GLP/",
                "sku": "B07S896GLP",
            }
        ],
    }


def _pattern_draft():
    return {
        "kind": "pattern",
        "id": "modular-workbench-detachable-wings",
        "name": "Hybrid modular workbench with toggle-latched detachable wings",
        "solves": "Reconfigure a rolling workbench between 3x8 ft and 4x6 ft using detachable wings.",
        "mechanism": "edge-to-edge-draw-latch-wings",
        "summary": "Detachable wing sections align to the main benchtop and clamp across the seam with 4001 draw latches on leveling casters.",
        "tags": ["workbench", "modular", "detachable-wings", "hybrid-bench", "space-saving"],
        "uses": ["yuepin-4001-toggle-latch-ss", "vevor-gd-60fd-leveling-caster"],
        "best_for": ["small-garage-shop", "convertible-assembly-table"],
        "links": {
            "inspiration": [
                {
                    "url": "https://www.youtube.com/watch?v=MwGb4NK42O4&list=PLjtH1iIiftL3CP6_4_8VOwe5i9srRukdl&index=17",
                    "creator": "Matthew Peech",
                    "title": "The Perfect Hybrid Workbench System",
                }
            ]
        },
    }


class ArsenalTests(TestCase):
    def test_url_canonicalization_and_safety(self):
        self.assertEqual(
            schema.canonicalize_url(
                "https://www.youtube.com/watch?v=MwGb4NK42O4&list=PLjtH1iIiftL3CP6_4_8VOwe5i9srRukdl&index=17&t=95s"
            ),
            "https://youtu.be/MwGb4NK42O4?t=95s",
        )
        self.assertEqual(
            schema.canonicalize_url(
                "https://www.amazon.com/Kreg-Pocket-Hole-Screws-Pocket-Count/dp/B01E1E8AJ8/?th=1&ref=sr_1_1"
            ),
            "https://www.amazon.com/dp/B01E1E8AJ8",
        )
        self.assertEqual(
            schema.canonicalize_url(
                "https://www.vevor.com/leveling-caster/item-p_010204315823?adp=gmc&srsltid=XYZ123"
            ),
            "https://www.vevor.com/leveling-caster/item-p_010204315823",
        )
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "https://example.com/bad url"):
            with self.assertRaises(ValueError):
                schema.canonicalize_url(bad)

    def test_rubric_gates_and_warnings(self):
        # Bookmark succeeds even without full datasheet dimensions.
        bookmark = schema.validate_hardware(_latch_bookmark_draft())
        self.assertEqual(bookmark["verification"], "bookmark")
        self.assertEqual(
            bookmark["links"]["inspiration"][0]["url"],
            "https://youtu.be/MwGb4NK42O4",
        )

        # Datasheet caster missing required wheel_diameter_mm or height must fail.
        bad_caster = _caster_draft()
        del bad_caster["dimensions"]["wheel_diameter_mm"]
        with self.assertRaises(ValueError):
            schema.validate_hardware(bad_caster)

        # Pack total load without per-unit rating triggers an intake warning.
        pack_warn_caster = _caster_draft()
        del pack_warn_caster["properties"]["load_rating_per_unit_kg"]
        pack_warn_caster["properties"]["pack_total_load_kg"] = 499.0
        validated = schema.validate_hardware(pack_warn_caster)
        warnings = schema.check_warnings(validated)
        self.assertTrue(any("load_rating_per_unit_kg" in w for w in warnings))

    def test_deduplication_and_listing_attachment(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Kreg 250-pack vs built-in kreg-sml-c125-100 should trigger pack_variant dedupe.
            kreg_250 = {
                "id": "kreg-sml-c125-250",
                "name": "Kreg #8 x 1-1/4 in coarse pocket screw (250-pack)",
                "category": "fastener",
                "verification": "datasheet",
                "manufacturer": "Kreg",
                "model": "SML-C125-250",
                "solves": "Coarse-thread pocket-hole screw for 3/4 in softwood and plywood joinery.",
                "dimensions": {"length_mm": 31.75, "for_stock_thickness_mm": 19.05},
                "listings": [
                    {
                        "retailer": "Amazon",
                        "url": "https://www.amazon.com/Kreg-Pocket-Hole-Screws/dp/B01E1E8AJ8/?th=1",
                        "sku": "B01E1E8AJ8",
                        "pack_quantity": 250,
                    }
                ],
                "evidence": ["Amazon B01E1E8AJ8 / Kreg SML-C125-250"],
            }
            review = intake.inspect_draft(kreg_250, root)
            self.assertTrue(review["ok"])
            reasons = {d["reason"] for d in review["entries"][0]["duplicates"]}
            self.assertIn("pack_variant", reasons)

            # Attaching listing to built-in item creates a clean overlay without duplicating part.
            res = arsenal.execute(
                SimpleNamespace(
                    operation="link",
                    id="kreg-sml-c125-100",
                    retailer="Amazon",
                    url="https://www.amazon.com/Kreg-Pocket-Hole-Screws/dp/B01E1E8AJ8/?th=1",
                    sku="B01E1E8AJ8",
                    pack=250,
                    note="250-pack indoor zinc",
                ),
                root,
            )
            self.assertEqual(res["item"]["id"], "kreg-sml-c125-100-local")
            self.assertEqual(res["item"]["relates_to"], ["kreg-sml-c125-100"])
            self.assertEqual(
                res["item"]["listings"][0]["url"],
                "https://www.amazon.com/dp/B01E1E8AJ8",
            )

    def test_ingest_promote_search_and_decision_cards(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            batch = {
                "schema": 1,
                "items": [_caster_draft(), _hinge_draft(), _latch_bookmark_draft()],
                "patterns": [_pattern_draft()],
            }

            dry = intake.inspect_draft(batch, root)
            self.assertTrue(dry["ok"])
            self.assertFalse(store.arsenal_dir(root).exists())

            committed = intake.commit_draft(batch, root)
            self.assertEqual(len(committed["committed"]), 4)
            self.assertTrue(store.hardware_path(root).is_file())
            self.assertTrue(store.patterns_path(root).is_file())

            # Ranked synonym/problem search returns compact decision cards.
            wheel_hits = index.search(root, "retractable workbench wheel")
            self.assertGreaterEqual(wheel_hits["count"], 1)
            top = wheel_hits["items"][0]
            self.assertEqual(top["id"], "vevor-gd-60fd-leveling-caster")
            self.assertEqual(top["verification"], "datasheet")
            self.assertIn("load_rating_per_unit_kg", top["headline_specs"])
            self.assertIn("4_bolt_rect", top["mount_summary"])
            self.assertNotIn("links", top)
            self.assertNotIn("evidence", top)

            # Alias numeric filter works across categories.
            heavy_hits = index.search(root, where=["load_kg>=120"], scope="arsenal")
            self.assertEqual([i["id"] for i in heavy_hits["items"]], ["vevor-gd-60fd-leveling-caster"])

            # Pattern search surfaces Matthew Peech's modular wings pattern.
            pat_hits = index.search(root, "detachable wings", kind="pattern")
            self.assertEqual(pat_hits["items"][0]["id"], "modular-workbench-detachable-wings")

            # Hinge search finds face-frame Blum hinge.
            hinge_hits = index.search(root, "face frame soft close hinge")
            self.assertEqual(hinge_hits["items"][0]["id"], "blum-compact-blumotion-face-frame")

            # --cad-ready excludes bookmark items.
            cad_ready = index.search(root, "toggle latch", cad_ready=True, scope="arsenal")
            self.assertEqual(cad_ready["count"], 0)

            # Special FTS5 characters never crash search.
            special = index.search(root, '3/4" #8-32 (M6) OR NOT *')
            self.assertIsInstance(special["items"], list)

            # Show returns full record + used_in_patterns cross-reference.
            full = index.get_item(root, "yuepin-4001-toggle-latch-ss")
            self.assertEqual(full["used_in_patterns"][0]["id"], "modular-workbench-detachable-wings")

            # Promote latch from bookmark -> measured after adding caliper hole centers.
            promoted = store.promote_hardware(
                root,
                "yuepin-4001-toggle-latch-ss",
                verification="measured",
                dimensions={"base_hole_spacing_mm": 16.0, "hole_diameter_mm": 4.2},
                evidence=["Measured with digital calipers on sample latch"],
            )
            self.assertEqual(promoted["verification"], "measured")
            self.assertNotIn("base_hole_spacing_mm", promoted["missing_for_cad"])
            self.assertIn("catch_hole_spacing_mm", promoted["missing_for_cad"])

            cad_ready_after = index.search(root, "toggle latch", cad_ready=True, scope="arsenal")
            self.assertEqual(cad_ready_after["count"], 1)

            chk = arsenal.check_workspace(root)
            self.assertEqual(chk["hardware_count"], 3)
            self.assertEqual(chk["pattern_count"], 1)

    def test_mcp_arsenal_opt_in_and_privacy(self):
        # Off by default on both project and --studio servers.
        default_studio = server.Server(studio=True)
        self.assertNotIn("search_arsenal", default_studio.tools)
        self.assertNotIn("get_arsenal_item", default_studio.tools)
        self.assertNotIn("get_arsenal_rubric", default_studio.tools)

        parser = argparse.ArgumentParser()
        server.register(parser.add_subparsers())
        with redirect_stdout(StringIO()) as out:
            rc = server.run(parser.parse_args(["mcp", "--studio", "--allow-arsenal", "--config"]))
        self.assertEqual(rc, 0)
        cfg = json.loads(out.getvalue())["mcpServers"]["cad-workshop"]
        self.assertIn("--allow-arsenal", cfg["args"])

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            intake.commit_draft(
                {"schema": 1, "items": [_caster_draft()], "patterns": [_pattern_draft()]},
                root,
            )
            with patch.object(core, "data_root", return_value=root):
                srv = server.Server(studio=True, arsenal=True)
                for tool_name in server.ARSENAL_TOOLS:
                    tdef = srv.tools[tool_name]
                    self.assertTrue(tdef["annotations"]["readOnlyHint"])
                    self.assertFalse(tdef["annotations"]["openWorldHint"])
                    self.assertFalse(tdef["inputSchema"]["additionalProperties"])

                res = _unpack(
                    srv.call(
                        "search_arsenal",
                        {
                            "query": "retractable wheel",
                            "cad_ready": True,
                            "filter": "load_kg>=100",
                        },
                    )
                )
                self.assertEqual(res["items"][0]["id"], "vevor-gd-60fd-leveling-caster")
                self.assertNotIn(str(root), json.dumps(res))

                full = _unpack(
                    srv.call("get_arsenal_item", {"id": "vevor-gd-60fd-leveling-caster"})
                )
                self.assertEqual(full["used_in_patterns"][0]["id"], "modular-workbench-detachable-wings")
                self.assertNotIn(str(root), json.dumps(full))

                rubric = _unpack(srv.call("get_arsenal_rubric", {"category": "caster"}))
                self.assertIn("caster", rubric["rubrics"])
